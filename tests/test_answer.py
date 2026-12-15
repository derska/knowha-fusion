"""Antworten mit Fundstelle: Stellen finden, Prompt, Zitatprüfung, API. Ohne strata: ein nachgestelltes Modell
antwortet mit festem JSON und merkt sich den Prompt."""

import json

import pytest
from fastapi.testclient import TestClient

from app import db, main
from app.answer import ask, retrieve as ret
from app.answer.ask import AnswerError, answer_question, check_citations, parse_answer
from app.answer.retrieve import retrieve
from app.bible.quotes import name_key
from app.importer.sync import import_file
from app.llm.client import LLMError, LLMResult
from app.search.passages import QueryError
from conftest import DATA


class FakeModel:
    def __init__(self, answer=None, fail=False, raw=None, finish="stop"):
        self.answer = answer if answer is not None else {"antwort": "", "belege": [], "fehlt": ""}
        self.fail = fail
        self.raw = raw
        self.finish = finish
        self.prompts = []

    def chat(self, system, user, *, max_tokens=None, temperature=0.0, json_schema=None, schema_name="antwort"):
        self.prompts.append(user)
        if self.fail:
            raise LLMError("LLM-Endpunkt nicht erreichbar (URLError)")
        text = self.raw if self.raw is not None else json.dumps(self.answer, ensure_ascii=False)
        return LLMResult(text=text, reasoning="nachgedacht", model="nachgestellt", tokens_in=100, tokens_out=50,
                         duration_ms=1234, attempts=1, finish_reason=self.finish)


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "t.sqlite")
    db.migrate(c)
    import_file(c, DATA / "beispielroman.txt")
    yield c
    c.close()


def add_figure(conn, name, aliases=(), status="confirmed"):
    fid = conn.execute("INSERT INTO figure (name, status) VALUES (?, ?)", (name, status)).lastrowid
    for a in (name, *aliases):
        conn.execute("INSERT INTO figure_alias (figure_id, alias, alias_key) VALUES (?, ?, ?)", (fid, a, name_key(a)))
    conn.commit()
    return fid


def add_relation(conn, from_id, to_id, kind, status="confirmed"):
    conn.execute("INSERT INTO relation (from_id, to_id, kind, kind_key, status, origin) VALUES (?, ?, ?, ?, ?, 'autor')",
                 (from_id, to_id, kind, kind.casefold(), status))
    conn.commit()


def spans(r):
    return [(p.n, p.chapter_ordinal, p.par_start, p.par_end) for p in r.passages]


# --- Stellen finden ------------------------------------------------------------------------------------------------

def test_question_words_without_stopwords(conn):
    r = retrieve(conn, "Wann liest Ilka den Brief?")
    assert r.terms == ["liest", "ilka", "brief"]


def test_question_without_searchable_word(conn):
    with pytest.raises(QueryError):
        retrieve(conn, "Wer ist es denn?")


def test_passages_in_book_order_with_context_and_merged(conn):
    r = retrieve(conn, "Was schuldet Jonte dem Onkel?")
    # Kapitel 3: Treffer in Absatz 1, 2, 3 mit Zusammenhang ergeben einen Ausschnitt
    assert spans(r) == [(1, 1, 2, 4), (2, 2, 3, 5), (3, 3, 1, 4)]
    third = r.passages[2]
    assert third.hit_paragraphs == [1, 2, 3]
    assert third.paragraphs[1].startswith("Ilka saß im Dunkeln und las endlich den Brief.")


def test_paragraph_with_more_question_words_comes_first(conn, monkeypatch):
    monkeypatch.setattr(ret, "MAX_HITS", 1)
    monkeypatch.setattr(ret, "CONTEXT", 0)
    r = retrieve(conn, "Was schuldet Jonte dem Onkel?")
    # nur Kapitel 3, Absatz 2 enthält alle drei Wörter (Onkel, Jonte, schulde)
    assert spans(r) == [(1, 3, 2, 2)]
    assert r.truncated


def test_until_chapter(conn):
    r = retrieve(conn, "Was schuldet Jonte dem Onkel?", until=2)
    assert {p.chapter_ordinal for p in r.passages} == {1, 2}


def test_budget_limits_characters(conn, monkeypatch):
    monkeypatch.setattr(ret, "MAX_CONTEXT_CHARS", 400)
    r = retrieve(conn, "Was schuldet Jonte dem Onkel?")
    assert sum(len(t) for p in r.passages for t in p.paragraphs) <= 400 or len(r.passages) == 1
    assert r.truncated


def test_figure_in_question_adds_its_other_names(conn):
    add_figure(conn, "Hinnerk Brenner", ["Onkel Hinnerk"])
    add_figure(conn, "Verworfen", ["Leuchtturm"], status="rejected")
    r = retrieve(conn, "Was wollte Onkel Hinnerk?")
    assert "brenn" in r.terms  # aus dem Eigennamen der Figur
    assert len(r.figure_ids) == 1
    assert any(p.chapter_ordinal == 1 and 1 in p.hit_paragraphs for p in r.passages)  # „Ilka Brenner kam …“
    assert retrieve(conn, "Wo steht der Leuchtturm?").figure_ids == []  # verworfene Figur zählt nicht


# --- Zitate prüfen -------------------------------------------------------------------------------------------------

def test_citation_checked_against_passage_and_moved_or_rejected(conn):
    r = retrieve(conn, "Was schuldet Jonte dem Onkel?")
    belege = [
        {"stelle": 3, "zitat": "Seitdem schulde Jonte ihm etwas"},             # richtig
        {"stelle": 1, "zitat": "„Ich weiß es jetzt“, sagte sie."},             # steht in Stelle 3
        {"stelle": 2, "zitat": "Jonte gestand alles unter Tränen."},           # erfunden
        {"stelle": 3, "zitat": "Seitdem schulde Jonte ihm etwas"},             # doppelt
    ]
    cits = check_citations(belege, r.passages)
    assert [(c.stelle, c.verified, c.chapter_ordinal, c.paragraph) for c in cits] == [
        (3, True, 3, 2), (3, True, 3, 4), (2, False, None, None)]
    assert cits[0].text.startswith("Ilka saß im Dunkeln")


def test_parse_answer_tolerant():
    data = parse_answer('```json\n{"antwort": "Im dritten Kapitel [1].", "belege": [{"stelle": "x", "zitat": "abc"},'
                        ' {"stelle": 1, "zitat": " "}], "fehlt": null}\n```')
    assert data == {"antwort": "Im dritten Kapitel [1].", "belege": [{"stelle": None, "zitat": "abc"}], "fehlt": ""}
    with pytest.raises(AnswerError):
        parse_answer("Ich weiß es nicht.")
    with pytest.raises(AnswerError):
        parse_answer('{"antwort": "  ", "belege": [], "fehlt": ""}')


# --- Ganze Frage ---------------------------------------------------------------------------------------------------

def test_answer_with_checked_citations_and_logged_call(conn):
    model = FakeModel({"antwort": "Jonte schuldet dem Onkel etwas, weil dieser ihn gerettet hat [3].",
                       "belege": [{"stelle": 3, "zitat": "er habe Jonte vor dreißig Jahren aus dem Wasser gezogen"},
                                  {"stelle": 1, "zitat": "Jonte war ein Schmuggler."}],
                       "fehlt": "Was genau zurückgezahlt werden soll, steht nicht da."})
    res = answer_question(conn, model, model="testmodell", question="Was schuldet Jonte dem Onkel?")
    assert res["answer"].endswith("[3].")
    assert res["missing"].startswith("Was genau")
    assert [(c["stelle"], c["verified"], c["paragraph"]) for c in res["citations"]] == [(3, True, 2), (1, False, None)]
    assert len(res["passages"]) == 3 and res["duration_ms"] == 1234
    prompt = model.prompts[0]
    assert "Frage: Was schuldet Jonte dem Onkel?" in prompt
    assert "[3] Kapitel 3 „Sturmflut“, Absätze 1–4" in prompt
    assert "Story-Bibel" not in prompt  # keine Figur bekannt
    row = conn.execute("SELECT purpose, prompt_version, response_text, error FROM llm_call").fetchone()
    assert (row["purpose"], row["prompt_version"], row["error"]) == ("antwort", ask.PROMPT_VERSION, None)
    assert json.loads(row["response_text"])["antwort"] == res["answer"]


def test_prompt_contains_confirmed_bible_facts_and_chapter_limit(conn):
    ilka = add_figure(conn, "Ilka Brenner", ["Ilka"])
    jonte = add_figure(conn, "Jonte Matthiesen", ["Jonte"])
    geist = add_figure(conn, "Geist", status="proposed")
    add_relation(conn, jonte, ilka, "Nachbar")
    add_relation(conn, jonte, ilka, "Verehrer", status="proposed")
    add_relation(conn, geist, ilka, "Spuk")
    model = FakeModel({"antwort": "Ja [1].", "belege": [], "fehlt": ""})
    res = answer_question(conn, model, model="m", question="Kennt Jonte Ilka?", until=2)
    prompt = model.prompts[0]
    assert "bis einschließlich Kapitel 2" in prompt
    assert "- Jonte Matthiesen ist Nachbar von Ilka Brenner (besteht)." in prompt
    assert "Verehrer" not in prompt and "Spuk" not in prompt  # nur Bestätigtes
    assert res["figures"] == ["Ilka Brenner", "Jonte Matthiesen"]
    assert "Sturmflut" not in prompt


def test_no_passage_no_model_call(conn):
    model = FakeModel()
    res = answer_question(conn, model, model="m", question="Was ist mit dem Zeppelin?")
    assert res["passages"] == [] and res["answer"] is None
    assert model.prompts == []
    assert conn.execute("SELECT count(*) FROM llm_call").fetchone()[0] == 0


def test_model_error_is_logged(conn):
    with pytest.raises(AnswerError, match="nicht erreichbar"):
        answer_question(conn, FakeModel(fail=True), model="m", question="Wer ist Dr. Hansen?")
    assert conn.execute("SELECT error FROM llm_call").fetchone()[0].startswith("LLM-Endpunkt")


def test_cut_off_answer_is_an_error(conn):
    with pytest.raises(AnswerError, match="Längengrenze"):
        answer_question(conn, FakeModel(raw='{"antwort": "Dr. Han', finish="length"), model="m",
                        question="Wer ist Dr. Hansen?")


# --- API -----------------------------------------------------------------------------------------------------------

def test_api_ask(settings):
    model = FakeModel({"antwort": "Ein Arzt vom Festland [1].",
                       "belege": [{"stelle": 1, "zitat": "Dr. Hansen vom Festland schickte per Funk Grüße"}],
                       "fehlt": ""})
    app = main.create_app(settings, llm_factory=lambda: model)
    with TestClient(app) as c:
        c.post("/api/import?filename=beispielroman.txt", content=(DATA / "beispielroman.txt").read_bytes())
        r = c.post("/api/ask", json={"question": "Wer ist Dr. Hansen?"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["citations"][0]["verified"] and body["citations"][0]["chapter_ordinal"] == 3
        assert body["missing"] is None
        only = c.post("/api/ask", json={"question": "Wer ist Dr. Hansen?", "passages_only": True}).json()
        assert only["answer"] is None and len(only["passages"]) == 1 and len(model.prompts) == 1
        assert c.post("/api/ask", json={"question": "Wer ist es?"}).status_code == 422
        assert c.post("/api/ask", json={"question": ""}).status_code == 422
        model.fail = True
        r = c.post("/api/ask", json={"question": "Wer ist Dr. Hansen?"})
        assert r.status_code == 502 and "Sprachmodell" in r.json()["detail"]
