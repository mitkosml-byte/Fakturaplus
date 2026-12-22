"""Rights by what is ticked, not by the role (step Е). The accounts list -
everyone's email and rights - is for whoever manages the users, not for
every manager. The deadlines and the price list have theirs in their own
tests (test_deadlines, test_price_list, test_calendar). Invented people
only."""
import server
from tests.test_whole_program_fixes import _company, _user


def test_the_accounts_list_is_for_whoever_manages_the_users(client):
    company_id, _, owner = _company()
    manager_id, manager = _user(company_id, "manager", list(server.ROLE_PERMISSIONS["manager"]), "Мария Примерова")
    _, accountant = _user(company_id, "accountant", list(server.ROLE_PERMISSIONS["accountant"]), "Счетоводител Примеров")
    _, staff = _user(company_id, "staff", [], "Мила Примерова")

    listed = client.get("/api/auth/users", headers=owner)
    assert listed.status_code == 200
    assert {u["user_id"]: u["email"] for u in listed.json()}[manager_id] == f"{manager_id}@test.com"
    for headers in (manager, accountant, staff):
        assert client.get("/api/auth/users", headers=headers).status_code == 403

    # The team list stays the manager's to work with - without the emails.
    team = client.get("/api/employees", headers=manager)
    assert team.status_code == 200 and team.json()
    assert all(person["email"] is None for person in team.json())
