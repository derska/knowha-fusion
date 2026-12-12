from app.importer.parse import parse_text, read_export
from conftest import DATA

def test_sample_novel_structure():
    text, encoding = read_export(DATA / "beispielroman.txt")
    result = parse_text(text)
    assert encoding == "utf-8"
    assert [c.title for c in result.chapters] == ["Der Leuchtturm von Kranichsand", "Der Brief unter der Treppe",
                                                  "Sturmflut"]
    assert [len(c.scenes) for c in result.chapters] == [1, 2, 2]
    assert [len(c.paragraphs) for c in result.chapters] == [4, 5, 5]
    assert result.warnings == []


K = "\n" * 4  # drei Leerzeilen


def test_chapter_after_more_than_two_blank_lines():
    text = "Titel A\n\nA1 ist ein Satz.\nA2 ist auch einer." + K + "Titel B\n\nB1 beginnt das Kapitel."
    a, b = parse_text(text).chapters
    assert a.title == "Titel A" and a.scenes == [["A1 ist ein Satz.", "A2 ist auch einer."]]
    assert b.title == "Titel B" and b.scenes == [["B1 beginnt das Kapitel."]]


def test_two_blank_lines_are_not_enough():
    text = "Titel A\n\nEin Satz.\n\n\nTitel B\n\nNoch ein Satz."
    (chapter,) = parse_text(text).chapters
    assert chapter.paragraphs == ["Ein Satz.", "Titel B", "Noch ein Satz."]


def test_chapter_may_start_with_dialogue_and_title_may_have_punctuation():
    text = "Titel A\n\nEin Satz." + K + "Wohin jetzt?\n\n„Komm her“\n„Nein!“, sagte sie."
    _, b = parse_text(text).chapters
    assert b.title == "Wohin jetzt?" and b.paragraphs == ["„Komm her“", "„Nein!“, sagte sie."]
    text = "Titel A\n\nEin Satz." + K + "»Ja«\n\nText."
    assert parse_text(text).chapters[1].title == "»Ja«"


def test_title_needs_fewer_than_ten_words():
    nine = "eins zwei drei vier fünf sechs sieben acht neun"
    assert parse_text("A\n\nText." + K + nine + "\n\nText.").chapters[1].title == nine
    result = parse_text("A\n\nText." + K + nine + " zehn\n\nText.")
    assert len(result.chapters) == 1
    assert "nach 3 Leerzeilen beginnt kein neues Kapitel" in result.warnings[0]


def test_title_needs_blank_line_and_text_after_it():
    result = parse_text("A\n\nText." + K + "Kurze Zeile\nText direkt danach.")
    assert len(result.chapters) == 1 and result.chapters[0].paragraphs[-2:] == ["Kurze Zeile", "Text direkt danach."]
    assert len(result.warnings) == 1
    assert len(parse_text("A\n\nText." + K + "Ende").chapters) == 1  # nichts mehr danach
    assert len(parse_text("A\n\nText." + K + "Titel\n\n***\n\nText.").chapters) == 1  # Trenner ist kein Text


def test_first_line_of_file_needs_no_blank_lines():
    (chapter,) = parse_text("\n  \nTitel\n\nText.").chapters
    assert chapter.title == "Titel"


def test_blank_lines_alone_start_no_scene():
    (chapter,) = parse_text("Titel\n\nEins.\n\nZwei.\n\n\nDrei.").chapters
    assert chapter.scenes == [["Eins.", "Zwei.", "Drei."]]


def test_separators_start_scenes():
    for sep in ["***", "* * *", "---", "___", "===", "~~~", "###", "•••", "*-*"]:
        text = f"Titel\n\nEins.\n\n{sep}\n\nZwei.\n{sep}\nDrei."
        (chapter,) = parse_text(text).chapters
        assert chapter.scenes == [["Eins."], ["Zwei."], ["Drei."]], sep


def test_two_characters_or_mixed_text_are_no_separator():
    (chapter,) = parse_text("Titel\n\nEins.\n**\nZwei *** drei.").chapters
    assert chapter.paragraphs == ["Eins.", "**", "Zwei *** drei."]


def test_separator_after_title_makes_no_empty_scene():
    (chapter,) = parse_text("Titel\n\nEins.\n***\n***\nZwei.").chapters
    assert chapter.scenes == [["Eins."], ["Zwei."]]


def test_text_before_first_chapter_is_skipped_with_warning():
    result = parse_text("Mein Roman\nvon Niemand" + K + "Titel\n\nEin Satz.")
    assert [c.title for c in result.chapters] == ["Titel"]
    assert result.warnings[0].startswith("Vor dem ersten Kapitel stehen 2 Zeilen")


def test_windows_line_endings_and_whitespace_lines():
    text = "Titel\r\n \r\nEins.  \r\nZwei.\r\n * * * \r\nDrei.\r\n \t\r\n\r\n  \r\nB\r\n\r\nVier.\r\n"
    a, b = parse_text(text).chapters
    assert a.scenes == [["Eins.", "Zwei."], ["Drei."]] and b.title == "B"


def test_text_and_hash_are_independent_of_export_noise():
    a = parse_text("Titel\n\nEins.\nZwei.\n***\nDrei.").chapters[0]
    b = parse_text("\r\nTitel  \r\n\r\n\r\nEins.\r\n\r\nZwei.   \r\n\r\n* * *\r\n\r\nDrei.\r\n\r\n").chapters[0]
    assert a.text == b.text == "Titel\n\nEins.\nZwei.\n\nDrei."
    assert a.content_hash == b.content_hash


def test_word_count_excludes_title():
    assert parse_text("Ein langer Titel\n\nDrei Wörter hier.").chapters[0].word_count == 3


def test_no_chapter_recognised():
    result = parse_text("Nur ein Satz, der viel zu lang für einen Titel ist und weiter geht.\nUnd noch einer.")
    assert result.chapters == [] and result.warnings[0].startswith("Kein Kapitelanfang erkannt")


def test_empty_text():
    assert parse_text("").chapters == []
    assert parse_text("\n\n  \n").chapters == []


def test_cp1252_export_is_read(tmp_path):
    f = tmp_path / "export.txt"
    f.write_bytes("Titel\n\nGrüße aus Kranichsand".encode("cp1252"))
    text, encoding = read_export(f)
    assert encoding == "cp1252" and "Grüße" in text
