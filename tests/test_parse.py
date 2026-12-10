from app.importer.parse import parse_text, read_export
from conftest import DATA

KAPITEL = "\n" * 6  # 5 Leerzeilen zwischen Kapiteln


def test_sample_novel_structure():
    text, encoding = read_export(DATA / "beispielroman.txt")
    result = parse_text(text)
    assert encoding == "utf-8"
    assert [c.title for c in result.chapters] == ["Der Leuchtturm von Kranichsand", "Der Brief unter der Treppe",
                                                  "Sturmflut"]
    assert [len(c.scenes) for c in result.chapters] == [1, 2, 2]
    assert [len(c.paragraphs) for c in result.chapters] == [4, 5, 5]
    assert result.warnings == []


def test_paragraph_scene_chapter_rules():
    text = "Titel A\n\nA1\nA2\n\nA3" + KAPITEL + "Titel B\n\nB1\n\n\nB2"
    a, b = parse_text(text).chapters
    assert a.title == "Titel A" and a.scenes == [["A1", "A2"], ["A3"]]
    assert b.title == "Titel B" and b.scenes == [["B1"], ["B2"]]  # 2 Leerzeilen: Szene, kein Kapitel


def test_three_blank_lines_already_start_a_chapter():
    chapters = parse_text("Titel A\nText A\n\n\n\nTitel B\nText B").chapters
    assert [c.title for c in chapters] == ["Titel A", "Titel B"]


def test_title_directly_followed_by_text():
    (chapter,) = parse_text("Titel\nErster Absatz\nZweiter Absatz").chapters
    assert chapter.title == "Titel" and chapter.scenes == [["Erster Absatz", "Zweiter Absatz"]]


def test_leading_blanks_windows_line_endings_and_whitespace_lines():
    text = "\r\n\r\n  \r\nTitel\r\n\r\nEins  \r\nZwei\r\n \t\r\nDrei\r\n"
    (chapter,) = parse_text(text).chapters
    assert chapter.title == "Titel"
    assert chapter.scenes == [["Eins", "Zwei"], ["Drei"]]


def test_text_and_hash_are_independent_of_export_noise():
    a = parse_text("Titel\n\nEins\nZwei\n\nDrei").chapters[0]
    b = parse_text("\r\nTitel  \r\n\r\n\r\nEins\r\nZwei   \r\n\r\nDrei\r\n\r\n").chapters[0]
    assert a.text == b.text == "Titel\n\nEins\nZwei\n\nDrei"
    assert a.content_hash == b.content_hash


def test_word_count_excludes_title():
    assert parse_text("Ein langer Titel\nDrei Wörter hier.").chapters[0].word_count == 3


def test_warns_about_sentence_like_title_and_empty_chapter():
    result = parse_text("Das ist ein Satz." + KAPITEL + "Leeres Kapitel")
    assert len(result.warnings) == 3  # Satz-Titel, Kapitel 1 ohne Text, Kapitel 2 ohne Text
    assert result.warnings[0].startswith("Kapitel 1: Titel sieht aus wie ein Satz")


def test_empty_text():
    assert parse_text("").chapters == []
    assert parse_text("\n\n  \n").chapters == []


def test_cp1252_export_is_read(tmp_path):
    f = tmp_path / "export.txt"
    f.write_bytes("Titel\n\nGrüße aus Kranichsand".encode("cp1252"))
    text, encoding = read_export(f)
    assert encoding == "cp1252" and "Grüße" in text
