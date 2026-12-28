"""The week board (This week) in the terminal style: books' win chance, mismatch chips, weather."""
import re

import app as webapp


def page(path="/"):
    r = webapp.app.test_client().get(path)
    assert r.status_code == 200
    return r.data.decode()


def test_board_is_dark_and_has_the_new_columns():
    html = page()
    assert 'class="term"' in html
    if 'id="slate"' in html:
        assert "Books' win chance" in html and "Biggest mismatches" in html and ">Weather<" in html
        assert html.count('<tr class="dayrow"><th colspan="10">') >= 1


def test_board_never_words_a_pick():
    html = page()
    for banned in ("Edge to", "Favors", "Lean", "Best bet", "Lock"):
        assert not re.search(rf"\b{banned}\b", html), banned


def test_mismatch_chips_name_both_ranks():
    for w in range(1, 23):
        html = page(f"/?week={w}")
        chips = re.findall(r'<span class="chip-mm[^"]*" style="--h: ([0-9.]+)"[^>]*>([^<]+)</span>', html)
        if chips:
            for h, text in chips:
                assert 0 <= float(h) <= 0.95
                assert re.fullmatch(r"[A-Z]{2,3} [a-z0-9 ]+ \d{1,2} v \d{1,2}", text), text
            return
