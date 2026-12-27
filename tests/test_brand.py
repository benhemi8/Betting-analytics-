"""The product name shows in full in page titles and in the header."""
import pytest

import app as webapp
import settings


@pytest.mark.parametrize("url", ["/", "/teams", "/team/KC", "/matchup", "/players", "/positions", "/record"])
def test_full_name_in_title_and_header(url):
    html = webapp.app.test_client().get(url).data.decode()
    assert settings.BRAND == "Linework Analytics"
    title = html.split("<title>")[1].split("</title>")[0]
    assert title.endswith("Linework Analytics")
    assert 'Linework <span class="brand-rest">Analytics</span></a>' in html
    assert "Line Sheet" not in html
