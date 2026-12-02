import diskusi_pipe as dp


def test_parse_command():
    assert dp.parse_command("/dokumen my-app") == ("dokumen", "my-app")
    assert dp.parse_command("  /DESAIN warna hijau, dark mode ") == ("desain", "warna hijau, dark mode")
    assert dp.parse_command("/dokumen") == ("dokumen", "")
    assert dp.parse_command("ide: app catatan") == (None, "ide: app catatan")
    assert dp.parse_command("/dokumentasi lain") == (None, "/dokumentasi lain")


def test_slugify():
    assert dp.slugify("Catat Uang Harian!") == "catat-uang-harian"
    assert dp.slugify("`my_app.v2`") == "my_app.v2"
    assert dp.slugify("---") == ""


def test_strip_fence():
    assert dp.strip_fence("```markdown\n# BRD\nisi\n```") == "# BRD\nisi"
    assert dp.strip_fence("# BRD\n\n```bash\nls\n```") == "# BRD\n\n```bash\nls\n```"


def test_is_ok():
    assert dp.is_ok("OK")
    assert dp.is_ok(" ok. ")
    assert not dp.is_ok("1. BRD tidak menyebut metrik")


def test_find_repo_and_html():
    history = [
        {"role": "assistant", "content": "x **Repo:** https://github.com/Fqih/catat-uang dan lain"},
        {"role": "assistant", "content": "a\n```html\n<p>v1</p>\n```\nb\n```html\n<p>v2</p>\n```"},
    ]
    assert dp.find_repo(history) == "Fqih/catat-uang"
    assert dp.last_html(history) == "<p>v2</p>"
    assert dp.find_repo([]) is None
    assert dp.last_html([]) is None


def test_participants_with_fallback_and_role():
    pipe = dp.Pipe()
    pipe.valves.PARTICIPANTS = "A=m1;m2|peran a (detail),B=m3"
    assert pipe.participants() == [("A", "m1;m2", "peran a (detail)"), ("B", "m3", dp.DEFAULT_ROLE)]


def test_conversation_text_skips_system_and_labels_roles():
    text = dp.conversation_text([
        {"role": "user", "content": "ide app"},
        {"role": "assistant", "content": "panel"},
        {"role": "user", "content": [{"type": "text", "text": "lanjut"}]},
    ])
    assert text == "[Faqih]: ide app\n\n[Arka]: panel\n\n[Faqih]: lanjut"
