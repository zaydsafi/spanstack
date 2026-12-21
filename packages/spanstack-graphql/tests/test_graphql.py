# spanstack-graphql: schema, execution, validation, introspection, HTTP mount.
import asyncio
import json

import pytest
from spanstack_graphql import (
    ID,
    Argument,
    Boolean,
    EnumType,
    Field,
    Float,
    InputField,
    InputObjectType,
    Int,
    List,
    NonNull,
    ObjectType,
    Schema,
    String,
    mount_graphql,
    playground_html,
)

USERS = {
    "1": {"id": "1", "name": "Ada", "age": 36, "role": "ADMIN", "friend_ids": ["2"]},
    "2": {"id": "2", "name": "Bibi", "age": 28, "role": "USER", "friend_ids": ["1"]},
}
Role = EnumType("Role", {"ADMIN": "admin", "USER": "user"})
UserFilter = InputObjectType(
    "UserFilter",
    {"min_age": InputField(Int, default=0), "role": InputField(Role)},
)


def make_schema():
    def friends(user, info):
        return [USERS[i] for i in user["friend_ids"]]

    User = ObjectType(
        "User",
        lambda: {
            "id": Field(NonNull(ID)),
            "name": String,
            "age": Int,
            "score": Field(Float, resolver=lambda u, i: u["age"] / 2),
            "role": Field(Role, resolver=lambda u, i: "admin" if u["role"] == "ADMIN" else "user"),
            "friends": Field(List(User), resolver=friends),
            "greeting": Field(
                String,
                args={"prefix": Argument(String, default="Hi")},
                resolver=lambda u, i, prefix: f"{prefix} {u['name']}",
            ),
        },
    )

    async def current_user(root, info):
        await asyncio.sleep(0)
        return USERS[info.context["user_id"]]

    Query = ObjectType(
        "Query",
        {
            "user": Field(
                User,
                args={"id": Argument(NonNull(ID))},
                resolver=lambda root, info, id: USERS.get(id),
            ),
            "users": Field(List(User), resolver=lambda root, info: list(USERS.values())),
            "me": Field(User, resolver=current_user),
            "search": Field(
                List(User),
                args={"filter": Argument(UserFilter)},
                resolver=lambda root, info, filter=None: [
                    u
                    for u in USERS.values()
                    if u["age"] >= (filter or {}).get("min_age", 0)
                    and ((filter or {}).get("role") is None or u["role"].lower() == filter["role"])
                ],
            ),
            "boom": Field(String, resolver=lambda root, info: 1 / 0),
            "must": Field(NonNull(String), resolver=lambda root, info: None),
            "echo": Field(
                String,
                args={"text": Argument(String, default="hello"), "loud": Argument(Boolean)},
                resolver=lambda root, info, text, loud=None: text.upper() if loud else text,
            ),
        },
    )

    def rename(root, info, id, name):
        USERS[id]["name"] = name
        return USERS[id]

    Mutation = ObjectType(
        "Mutation",
        {
            "rename": Field(
                User,
                args={"id": Argument(NonNull(ID)), "name": Argument(NonNull(String))},
                resolver=rename,
            )
        },
    )
    return Schema(query=Query, mutation=Mutation)


@pytest.fixture()
def schema():
    USERS["1"]["name"] = "Ada"
    return make_schema()


def test_basic_query_alias_and_nested(schema):
    result = schema.execute_sync('{ me2: user(id: "1") { id name friends { name } } }')
    assert result.ok
    assert result.to_dict() == {
        "data": {"me2": {"id": "1", "name": "Ada", "friends": [{"name": "Bibi"}]}}
    }


def test_list_enum_float_and_arg_default(schema):
    result = schema.execute_sync("{ users { name role score greeting } }")
    users = result.data["users"]
    assert users[0] == {"name": "Ada", "role": "ADMIN", "score": 18.0, "greeting": "Hi Ada"}
    assert users[1]["role"] == "USER"


def test_variables_and_defaults(schema):
    query = (
        'query Get($id: ID!, $prefix: String = "Yo") '
        "{ user(id: $id) { greeting(prefix: $prefix) } }"
    )
    result = schema.execute_sync(query, variables={"id": "2"})
    assert result.data == {"user": {"greeting": "Yo Bibi"}}
    result = schema.execute_sync(query, variables={"id": "2", "prefix": "Salam"})
    assert result.data == {"user": {"greeting": "Salam Bibi"}}


def test_missing_required_variable(schema):
    result = schema.execute_sync("query Get($id: ID!) { user(id: $id) { name } }")
    assert not result.executed
    assert "was not provided" in result.errors[0].message
    assert "data" not in result.to_dict()


def test_variable_type_coercion_error(schema):
    result = schema.execute_sync(
        "query Get($id: ID!) { user(id: $id) { name } }", variables={"id": ["x"]}
    )
    assert result.errors and "$id" in result.errors[0].message


def test_mutation(schema):
    result = schema.execute_sync('mutation { rename(id: "1", name: "Ada L.") { name } }')
    assert result.data == {"rename": {"name": "Ada L."}}
    assert USERS["1"]["name"] == "Ada L."


def test_named_and_inline_fragments(schema):
    query = """
    { user(id: "1") { ...UserBits ... on User { age } } }
    fragment UserBits on User { id name }
    """
    result = schema.execute_sync(query)
    assert result.data == {"user": {"id": "1", "name": "Ada", "age": 36}}


def test_skip_include_directives(schema):
    query = """
    query($show: Boolean!) {
      user(id: "1") { name age @skip(if: $show) id @include(if: $show) }
    }
    """
    result = schema.execute_sync(query, variables={"show": True})
    assert result.data == {"user": {"name": "Ada", "id": "1"}}
    result = schema.execute_sync(query, variables={"show": False})
    assert result.data == {"user": {"name": "Ada", "age": 36}}


def test_unknown_field_validation(schema):
    result = schema.execute_sync('{ user(id: "1") { nickname } }')
    assert not result.executed
    assert "Cannot query field 'nickname' on type 'User'" in result.errors[0].message


def test_unknown_and_missing_arguments(schema):
    result = schema.execute_sync('{ user(identifier: "1") { name } }')
    messages = [e.message for e in result.errors]
    assert any("Unknown argument 'identifier'" in m for m in messages)
    assert any("argument 'id'" in m and "required" in m for m in messages)


def test_unknown_fragment_and_cycle(schema):
    result = schema.execute_sync('{ user(id: "1") { ...Missing } }')
    assert any("Unknown fragment 'Missing'" in e.message for e in result.errors)
    cyclic = """
    { user(id: "1") { ...A } }
    fragment A on User { name ...B }
    fragment B on User { age ...A }
    """
    result = schema.execute_sync(cyclic)
    assert any("Fragment cycle" in e.message for e in result.errors)


def test_syntax_error_and_unknown_operation(schema):
    result = schema.execute_sync("{ user(id: ) { name } }")
    assert result.errors and "Syntax error" in result.errors[0].message
    result = schema.execute_sync("query A { echo } query B { echo }", operation_name="C")
    assert "Unknown operation named 'C'" in result.errors[0].message
    result = schema.execute_sync("query A { echo } query B { echo }")
    assert "Must provide operation name" in result.errors[0].message
    result = schema.execute_sync("query A { echo } query B { echo }", operation_name="B")
    assert result.data == {"echo": "hello"}


def test_field_error_partial_data_and_path(schema):
    result = schema.execute_sync("{ boom echo }")
    assert result.executed
    assert result.data == {"boom": None, "echo": "hello"}
    assert result.errors[0].path == ["boom"]


def test_non_null_bubbling(schema):
    result = schema.execute_sync("{ must echo }")
    assert result.data is None
    assert any("non-nullable" in e.message for e in result.errors)


def test_async_resolver_and_context(schema):
    result = asyncio.run(schema.execute("{ me { name } }", context={"user_id": "2"}))
    assert result.data == {"me": {"name": "Bibi"}}


def test_input_object_and_enum_argument(schema):
    result = schema.execute_sync("{ search(filter: {min_age: 30}) { name } }")
    assert result.data == {"search": [{"name": "Ada"}]}
    result = schema.execute_sync(
        "query($f: UserFilter) { search(filter: $f) { name } }",
        variables={"f": {"role": "USER"}},
    )
    assert result.data == {"search": [{"name": "Bibi"}]}
    result = schema.execute_sync("{ search(filter: {nope: 1}) { name } }")
    assert result.errors and "unknown field" in result.errors[0].message


def test_introspection_schema_and_type(schema):
    result = schema.execute_sync(
        "{ __schema { queryType { name } mutationType { name } "
        "directives { name } types { name kind } } }"
    )
    data = result.data["__schema"]
    assert data["queryType"] == {"name": "Query"}
    assert data["mutationType"] == {"name": "Mutation"}
    assert {d["name"] for d in data["directives"]} == {"skip", "include"}
    type_names = {t["name"] for t in data["types"]}
    assert {"Query", "User", "Role", "UserFilter", "String"} <= type_names

    result = schema.execute_sync(
        '{ __type(name: "User") { name kind fields { name type { name kind '
        "ofType { name } } args { name } } } }"
    )
    user_type = result.data["__type"]
    assert user_type["kind"] == "OBJECT"
    fields = {f["name"]: f for f in user_type["fields"]}
    assert fields["id"]["type"] == {
        "name": None,
        "kind": "NON_NULL",
        "ofType": {"name": "ID"},
    }
    assert fields["greeting"]["args"] == [{"name": "prefix"}]
    assert schema.execute_sync('{ __type(name: "Nope") { name } }').data == {"__type": None}
    assert schema.execute_sync('{ user(id: "1") { __typename } }').data == {
        "user": {"__typename": "User"}
    }


class FakeApp:
    def __init__(self):
        self.handlers = {}

    def get(self, path):
        def decorator(fn):
            self.handlers[("GET", path)] = fn
            return fn

        return decorator

    def post(self, path):
        def decorator(fn):
            self.handlers[("POST", path)] = fn
            return fn

        return decorator


class FakeRequest:
    def __init__(self, payload=None, query_params=None, accept=""):
        self._payload = payload
        self.query_params = query_params or {}
        self.headers = {"accept": accept}

    async def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


def _body(response):
    return json.loads(response.body.decode("utf-8"))


def test_mount_graphql_post_get_and_playground(schema):
    app = FakeApp()
    mount_graphql(app, schema)
    assert ("POST", "/graphql") in app.handlers
    assert ("GET", "/graphql/playground") in app.handlers

    post = app.handlers[("POST", "/graphql")]
    response = asyncio.run(
        post(
            FakeRequest(
                {
                    "query": "query($id: ID!) { user(id: $id) { name } }",
                    "variables": {"id": "1"},
                    "operationName": None,
                }
            )
        )
    )
    assert response.status_code == 200
    assert _body(response) == {"data": {"user": {"name": "Ada"}}}

    bad = asyncio.run(post(FakeRequest({"query": "{ nope }"})))
    assert bad.status_code == 400
    assert "errors" in _body(bad)

    invalid_json = asyncio.run(post(FakeRequest(ValueError("bad json"))))
    assert invalid_json.status_code == 400

    get = app.handlers[("GET", "/graphql")]
    response = asyncio.run(get(FakeRequest(query_params={"query": "{ echo }"})))
    assert _body(response) == {"data": {"echo": "hello"}}

    page = asyncio.run(get(FakeRequest(accept="text/html")))
    assert page.status_code == 200
    assert b"Spanstack GraphQL" in page.body
    assert "/graphql" in playground_html("/graphql")


def test_selection_set_shape_validation(schema):
    assert schema.execute_sync('{ user(id: "1") }').errors
    assert schema.execute_sync("{ echo { nested } }").errors
    assert schema.execute_sync("subscription { echo }").errors
