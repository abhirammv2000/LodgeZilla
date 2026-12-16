from sqlalchemy import text

from app.db import engine

from .conftest import TEST_USER_NAME, TEST_USER_PASSWORD


def _stored_password(name):
    with engine.connect() as connection:
        return connection.execute(
            text("SELECT password FROM users WHERE name = :n"), {"n": name}
        ).scalar_one()


def test_login_with_valid_credentials(client):
    response = client.post(
        "/api/auth/token", json={"name": TEST_USER_NAME, "password": TEST_USER_PASSWORD}
    )
    assert response.status_code == 200
    assert "access_token" in response.json()


def test_login_with_invalid_credentials(client):
    response = client.post(
        "/api/auth/token", json={"name": "invalid_user", "password": "invalid_password"}
    )
    assert response.status_code == 401
    assert "access_token" not in response.json()


def test_login_with_the_wrong_password(client):
    response = client.post("/api/auth/token", json={"name": TEST_USER_NAME, "password": "nope"})
    assert response.status_code == 401


def test_login_requires_both_name_and_password(client):
    assert client.post("/api/auth/token", json={"name": "x"}).status_code == 422
    assert client.post("/api/auth/token", json={"password": "x"}).status_code == 422


def test_login_upgrades_a_plaintext_password_to_argon2(client):
    """The seeded account stores its password as plaintext, like the original seed data did."""
    assert _stored_password(TEST_USER_NAME) == TEST_USER_PASSWORD

    response = client.post(
        "/api/auth/token", json={"name": TEST_USER_NAME, "password": TEST_USER_PASSWORD}
    )
    assert response.status_code == 200

    upgraded = _stored_password(TEST_USER_NAME)
    assert upgraded.startswith("$argon2")

    # And the hash still logs the account in on the next attempt.
    response = client.post(
        "/api/auth/token", json={"name": TEST_USER_NAME, "password": TEST_USER_PASSWORD}
    )
    assert response.status_code == 200


def test_create_user(client):
    user_data = {
        "user_id": 999,  # ignored: the database assigns ids
        "name": "brand_new_user",
        "password": "test_password",
        "userType": "tourist",
    }
    response = client.post("/api/auth/create", json=user_data)
    assert response.status_code == 200
    body = response.json()
    assert body["user_id"] != 999
    assert body["name"] == "brand_new_user"
    assert "password" not in body

    stored = _stored_password("brand_new_user")
    assert stored.startswith("$argon2")

    login = client.post(
        "/api/auth/token", json={"name": "brand_new_user", "password": "test_password"}
    )
    assert login.status_code == 200


def test_a_taken_name_is_409(client):
    """Login finds an account by name, so a second account with the same name could never log in."""
    response = client.post(
        "/api/auth/create", json={"name": TEST_USER_NAME, "password": "another", "userType": "host"}
    )
    assert response.status_code == 409
    assert _stored_password(TEST_USER_NAME) == TEST_USER_PASSWORD


def test_sign_up_needs_a_name_and_a_password(client):
    assert client.post("/api/auth/create", json={"name": "x"}).status_code == 422
    assert client.post("/api/auth/create", json={"password": "x"}).status_code == 422
