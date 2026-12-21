# Spanstack hello-world example.
# Run:  spanstack dev --app examples/hello-world/main.py:app
#   or: uv run spanstack dev --app main:app   (from this folder)
from spanstack_core import Application
from spanstack_http import Request

app = Application("hello-world")


@app.get("/")
async def home():
    return {"message": "Welcome to Spanstack"}


@app.get("/users/{id}")
async def show_user(id: int):
    return {"user_id": id}


@app.get("/hello/{name}")
async def hello(name: str, request: Request):
    return {"hello": name, "query": request.query_params}
