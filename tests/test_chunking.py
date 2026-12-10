from app.importer import chunking
from app.importer.chunking import chapter_pieces, fact_pieces, split_sentences, story_pieces


def test_sentence_split_respects_abbreviations_and_ordinals():
    p = "Am 3. Oktober kam die Flut. Dr. Hansen schickte Grüße, z. B. an Jonte. Dann war es still."
    assert split_sentences(p) == ["Am 3. Oktober kam die Flut.", "Dr. Hansen schickte Grüße, z. B. an Jonte.",
                                  "Dann war es still."]


def test_sentence_split_with_dialogue():
    p = "„Sie sind die Neue?“, fragte ein Mann. „Jonte Matthiesen. Ich hab den Schlüssel.“ Ilka nickte."
    assert split_sentences(p) == ["„Sie sind die Neue?“, fragte ein Mann.", "„Jonte Matthiesen.",
                                  "Ich hab den Schlüssel.“", "Ilka nickte."]


def test_story_pieces_keep_paragraph_numbers():
    pieces = story_pieces(["Eins.", "Zwei.", "Drei."], first_par=4)
    assert [(p.text, p.par_start, p.par_end) for p in pieces] == [("Eins.\nZwei.\nDrei.", 4, 6)]


def test_story_pieces_split_with_short_overlap(monkeypatch):
    monkeypatch.setattr(chunking, "STORY_MAX_CHARS", 25)
    pieces = story_pieces(["A" * 10, "B" * 10, "C" * 10], first_par=1)
    assert [(p.par_start, p.par_end) for p in pieces] == [(1, 2), (2, 3)]
    assert all(len(p.text) <= 25 for p in pieces)


def test_overlong_paragraph_is_split_at_sentences(monkeypatch):
    monkeypatch.setattr(chunking, "STORY_MAX_CHARS", 40)
    paragraph = "Der erste Satz ist hier. Der zweite Satz folgt. Der dritte Satz endet."
    pieces = story_pieces([paragraph], first_par=7)
    assert len(pieces) > 1
    assert all(p.par_start == p.par_end == 7 for p in pieces)
    assert " ".join(p.text for p in pieces).count("Satz") >= 3


def test_fact_pieces_are_overlapping_sentence_windows():
    pieces = fact_pieces(["Eins ist hier. Zwei ist da.", "Drei kommt."], first_par=1)
    assert [(p.text, p.par_start, p.par_end) for p in pieces] == [
        ("Eins ist hier. Zwei ist da.", 1, 1), ("Zwei ist da. Drei kommt.", 1, 2)]


def test_single_sentence_scene_gives_one_fact():
    assert [p.text for p in fact_pieces(["Nur ein Satz."], first_par=1)] == ["Nur ein Satz."]


def test_pieces_never_cross_scene_boundaries():
    scenes = [["Szene eins, Absatz eins.", "Szene eins, Absatz zwei."], ["Szene zwei beginnt."]]
    pieces = chapter_pieces(scenes)
    for scene_index, piece in pieces:
        if scene_index == 0:
            assert piece.par_end <= 2 and "zwei beginnt" not in piece.text
        else:
            assert piece.par_start == 3 and "eins" not in piece.text
