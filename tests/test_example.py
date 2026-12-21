from main import app
from spanstack_http import TestClient

client = TestClient(app)


def test_example_home():
    response = client.get("/")
    assert response.status_code == 200
    assert response.json() == {"message": "Welcome to Spanstack"}


def test_example_user():
    assert client.get("/users/42").json() == {"user_id": 42}


def test_example_hello_with_query():
    assert client.get("/hello/world?lang=en").json() == {
        "hello": "world",
        "query": {"lang": "en"},
    }
