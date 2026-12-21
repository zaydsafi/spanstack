from spanstack_core import Application, generate_openapi, generate_typescript_client
from spanstack_http import TestClient
from spanstack_validation import Integer, Schema, String

post_schema = Schema(
    {
        "title": String(required=True, min_length=1),
        "views": Integer(required=False),
    }
)


def make_app():
    app = Application("blog", env="testing")

    @app.get("/posts/{id:int}", name="posts.show", summary="Show a post", tags=["posts"])
    async def show(id: int):
        return {"id": id}

    @app.post(
        "/posts",
        name="posts.create",
        schema=post_schema,
        summary="Create a post",
        tags=["posts"],
        security=True,
        responses={201: post_schema},
    )
    async def create(request):
        return {"ok": True}

    v1 = app.api_version(1)

    @v1.get("/ping", name="ping")
    async def ping():
        return {"ok": True}

    return app


def test_openapi_document_shape():
    document = generate_openapi(make_app(), title="Blog API", version="1.2.3")
    assert document["openapi"] == "3.1.0"
    assert document["info"] == {"title": "Blog API", "version": "1.2.3"}
    assert document["components"]["securitySchemes"]["bearerAuth"]["scheme"] == "bearer"

    show = document["paths"]["/posts/{id}"]["get"]
    assert show["operationId"] == "posts_show"
    assert show["summary"] == "Show a post"
    assert show["parameters"] == [
        {"name": "id", "in": "path", "required": True, "schema": {"type": "integer"}}
    ]

    create = document["paths"]["/posts"]["post"]
    assert create["security"] == [{"bearerAuth": []}]
    body_schema = create["requestBody"]["content"]["application/json"]["schema"]
    assert body_schema["properties"]["title"]["type"] == "string"
    assert body_schema["required"] == ["title"]
    assert "201" in create["responses"]
    assert "422" in create["responses"]
    assert "401" in create["responses"]

    assert "/api/v1/ping" in document["paths"]


def test_mount_openapi_serves_json_and_docs():
    app = make_app()
    app.mount_openapi()
    client = TestClient(app)
    response = client.get("/openapi.json")
    assert response.status_code == 200
    assert response.json()["openapi"] == "3.1.0"
    docs = client.get("/docs")
    assert docs.status_code == 200
    assert "Spanstack API docs" in docs.text
    assert "/openapi.json" in docs.text


def test_typescript_client_generation():
    text = generate_typescript_client(make_app())
    assert "export class SpanstackClient" in text
    assert "export class SpanstackApiError" in text
    assert "export interface PostsCreateRequest" in text
    assert "title: string" in text
    assert "async postsShow(id: number)" in text
    assert "async postsCreate(body: PostsCreateRequest)" in text
    assert "`/posts/${encodeURIComponent(String(id))}`" in text
    assert "authorization: `Bearer ${token}`" in text
    # Accepts a pre-generated spec dict too.
    from_spec = generate_typescript_client(generate_openapi(make_app()))
    assert "postsCreate" in from_spec


def test_api_version_group_prefix_and_names():
    app = make_app()
    client = TestClient(app)
    assert client.get("/api/v1/ping").json() == {"ok": True}
    names = [route["name"] for route in app.list_routes()]
    assert "api.v1.ping" in names
