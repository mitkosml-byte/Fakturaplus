"""Each person's own colour style (Акаунт → Външен вид): kept with their
account, so that every device they sign in on shows it - and nobody else's
app changes. Invented people."""
from tests.test_whole_program_fixes import _company, _user, no_rate_limit  # noqa: F401 - a fixture


def test_a_person_keeps_their_own_colour_style(client):
    company_id, _, owner = _company()
    _, staff = _user(company_id, "staff", [], "Служител")

    # None chosen: the program's own, the sky of the day.
    assert client.get("/api/auth/me", headers=owner).json()["theme"] is None
    reply = client.put("/api/auth/me/theme", headers=owner, json={"theme": "ocean"})
    assert reply.status_code == 200 and reply.json() == {"theme": "ocean"}
    assert client.get("/api/auth/me", headers=owner).json()["theme"] == "ocean"

    # Another person's app is their own.
    assert client.get("/api/auth/me", headers=staff).json()["theme"] is None
    assert client.put("/api/auth/me/theme", headers=staff, json={"theme": "graphite"}).status_code == 200
    assert client.get("/api/auth/me", headers=staff).json()["theme"] == "graphite"
    assert client.get("/api/auth/me", headers=owner).json()["theme"] == "ocean"

    # And back to the sky of the day.
    assert client.put("/api/auth/me/theme", headers=owner, json={"theme": "sky"}).json() == {"theme": "sky"}
    assert client.get("/api/auth/me", headers=owner).json()["theme"] == "sky"


def test_only_the_styles_there_are(client):
    _, _, owner = _company()
    for wrong in ("pink", "", None, 5):
        assert client.put("/api/auth/me/theme", headers=owner, json={"theme": wrong}).status_code == 422
    assert client.get("/api/auth/me", headers=owner).json()["theme"] is None
    # Signed in only.
    assert client.put("/api/auth/me/theme", json={"theme": "ocean"}).status_code == 401


def test_signing_in_brings_the_style_along(client, no_rate_limit):  # noqa: F811 - the fixture
    company_id, _, owner = _company()
    email = f"theme_{company_id[-8:]}@test.com"
    password = "Passw0rd-1"
    reply = client.post("/api/auth/register", json={"email": email, "password": password, "name": "Тема Тестова"})
    assert reply.status_code == 200, reply.text
    token = reply.json()["session_token"]
    headers = {"Authorization": f"Bearer {token}"}
    # None chosen yet: the reply says so, for the app to follow.
    assert "theme" in reply.json()["user"] and reply.json()["user"]["theme"] is None
    assert client.put("/api/auth/me/theme", headers=headers, json={"theme": "sunset"}).status_code == 200
    login = client.post("/api/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    assert login.json()["user"]["theme"] == "sunset"

