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


def test_chapter_needs_isolated_short_line_followed_by_prose():
    text = "Titel A\n\nA1 ist ein Satz.\nA2 ist auch einer.\n\nTitel B\n\nB1 beginnt das Kapitel."
    a, b = parse_text(text).chapters
    assert a.title == "Titel A" and a.scenes == [["A1 ist ein Satz.", "A2 ist auch einer."]]
    assert b.title == "Titel B" and b.scenes == [["B1 beginnt das Kapitel."]]


def test_blank_lines_alone_start_neither_scene_nor_chapter():
    text = "Titel\n\nEins ist ein Satz.\n\n\n\n\nZwei ist ein Satz.\n\nDrei ist ein Satz."
    (chapter,) = parse_text(text).chapters
    assert chapter.scenes == [["Eins ist ein Satz.", "Zwei ist ein Satz.", "Drei ist ein Satz."]]


def test_separators_start_scenes():
    for sep in ["***", "* * *", "---", "___", "===", "~~~", "###", "•••", "*-*"]:
        text = f"Titel\n\nEins ist ein Satz.\n\n{sep}\n\nZwei ist ein Satz.\n{sep}\nDrei ist ein Satz."
        (chapter,) = parse_text(text).chapters
        assert chapter.scenes == [["Eins ist ein Satz."], ["Zwei ist ein Satz."], ["Drei ist ein Satz."]], sep


def test_two_characters_or_mixed_text_are_no_separator():
    text = "Titel\n\nEins ist ein Satz.\n**\nZwei *** drei."
    (chapter,) = parse_text(text).chapters
    assert chapter.scenes == [["Eins ist ein Satz.", "**", "Zwei *** drei."]]


def test_separator_counts_as_segment_start_and_never_makes_empty_scenes():
    text = "***\nTitel A\n\n***\n***\nIn A steht ein Satz.\n\n***\nTitel B\n\nIn B steht ein Satz."
    a, b = parse_text(text).chapters
    assert (a.title, a.scenes) == ("Titel A", [["In A steht ein Satz."]])
    assert (b.title, b.scenes) == ("Titel B", [["In B steht ein Satz."]])


def test_long_text_line_without_punctuation_counts_as_prose():
    (chapter,) = parse_text("Titel\n\nund dann ging sie ganz langsam die Treppe hinunter zum Hafen").chapters
    assert chapter.title == "Titel"


def test_not_a_title():
    base = "Titel\n\nEin erster Satz.\n\n{}\n\nEin weiterer Satz."
    for line in ["Das ist ein Satz.", "„Komm her“", "Neun Wörter sind für einen Titel leider eins zu viel",
                 "Wohin?"]:
        (chapter,) = parse_text(base.format(line)).chapters
        assert line in chapter.paragraphs, line
    # nicht isoliert: direkt davor oder danach Text
    for text in ["Titel\n\nEin Satz.\nKurze Zeile\n\nEin Satz.", "Titel\n\nEin Satz.\n\nKurze Zeile\nEin Satz."]:
        (chapter,) = parse_text(text).chapters
        assert "Kurze Zeile" in chapter.paragraphs


def test_short_line_without_prose_after_it_is_kept_and_warned():
    result = parse_text("Titel\n\nEin Satz.\n\nKapitel Zwei\n\nUntertitel\n\nJetzt geht es weiter.")
    assert [c.title for c in result.chapters] == ["Titel", "Untertitel"]
    assert result.chapters[0].paragraphs == ["Ein Satz.", "Kapitel Zwei"]
    assert result.warnings == ["Kapitel 1, Absatz 2: „Kapitel Zwei“ sieht aus wie ein Titel, danach folgt aber "
                               "kein Fließtext. Fehlt hier eine Kapitelgrenze?"]


def test_text_before_first_chapter_is_skipped_with_warning():
    result = parse_text("Mein Roman\nvon Niemand\n\nTitel\n\nEin Satz.")
    assert [c.title for c in result.chapters] == ["Titel"]
    assert result.warnings[0].startswith("Vor dem ersten Kapitel stehen 2 Zeilen")


def test_leading_blanks_windows_line_endings_and_whitespace_lines():
    text = "\r\n\r\n  \r\nTitel\r\n\r\nEins.  \r\nZwei.\r\n \t\r\n * * * \r\nDrei.\r\n"
    (chapter,) = parse_text(text).chapters
    assert chapter.title == "Titel"
    assert chapter.scenes == [["Eins.", "Zwei."], ["Drei."]]


def test_text_and_hash_are_independent_of_export_noise():
    a = parse_text("Titel\n\nEins.\nZwei.\n***\nDrei.").chapters[0]
    b = parse_text("\r\nTitel  \r\n\r\n\r\nEins.\r\n\r\nZwei.   \r\n\r\n* * *\r\n\r\nDrei.\r\n\r\n").chapters[0]
    assert a.text == b.text == "Titel\n\nEins.\nZwei.\n\nDrei."
    assert a.content_hash == b.content_hash


def test_word_count_excludes_title():
    assert parse_text("Ein langer Titel\n\nDrei Wörter hier.").chapters[0].word_count == 3


def test_no_chapter_recognised():
    result = parse_text("Nur ein Satz.\nUnd noch einer.")
    assert result.chapters == [] and result.warnings[0].startswith("Kein Kapitelanfang erkannt")


def test_empty_text():
    assert parse_text("").chapters == []
    assert parse_text("\n\n  \n").chapters == []


def test_cp1252_export_is_read(tmp_path):
    f = tmp_path / "export.txt"
    f.write_bytes("Titel\n\nGrüße aus Kranichsand".encode("cp1252"))
    text, encoding = read_export(f)
    assert encoding == "cp1252" and "Grüße" in text
