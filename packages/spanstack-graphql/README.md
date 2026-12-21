# spanstack-graphql

GraphQL for Spanstack. Stdlib-only, no dependencies.

```python
from spanstack_graphql import (
    Argument,
    Field,
    ID,
    List,
    NonNull,
    ObjectType,
    Schema,
    String,
    mount_graphql,
)

USERS = {"1": {"id": "1", "name": "Ada"}}

User = ObjectType(
    "User",
    {
        "id": Field(NonNull(ID)),
        "name": String,  # bare type = default resolver (dict key / attribute)
    },
)
Query = ObjectType(
    "Query",
    {
        "user": Field(
            User, args={"id": Argument(NonNull(ID))}, resolver=lambda root, info, id: USERS.get(id)
        ),
        "users": Field(List(User), resolver=lambda root, info: list(USERS.values())),
    },
)
Mutation = ObjectType(
    "Mutation",
    {
        "rename": Field(
            User,
            args={"id": Argument(NonNull(ID)), "name": Argument(NonNull(String))},
            resolver=lambda root, info, id, name: USERS[id].update(name=name) or USERS[id],
        ),
    },
)
schema = Schema(query=Query, mutation=Mutation)

result = schema.execute_sync('{ me: user(id: "1") { id name } }')
result.to_dict()  # {"data": {"me": {"id": "1", "name": "Ada"}}}

mount_graphql(app, schema)  # POST/GET /graphql + playground at /graphql/playground
```

- Types: `String/Int/Float/Boolean/ID`, custom `ScalarType`, `EnumType`,
  `ObjectType`, `InputObjectType`, `List(...)` / `NonNull(...)` wrappers,
  lazy references (`List(lambda: User)`) for recursive types.
- Execution: queries + serial mutations, variables with defaults, aliases,
  named/inline fragments, `@skip`/`@include`, sync **or** async resolvers
  (`resolver(parent, info, **args)`, `info.context` carries your context),
  partial data with field errors + `path`, NonNull bubbling.
- Validation before execution: unknown field/argument/directive/fragment,
  missing required argument/variable, wrong literal types, fragment cycles,
  selection-set shape, conflicting aliases. Parse/validation errors return
  `{"errors": [...]}` with no `data` key; HTTP maps them to 400.
- Introspection subset: `__typename` everywhere, `__schema`
  (`queryType`, `mutationType`, `types`, `directives`) and
  `__type(name:)` with `fields`/`args`/`ofType`/`enumValues`/`inputFields`.
- `mount_graphql(app, schema, path="/graphql")` duck-types `app.get/post`;
  POST takes JSON `{query, variables, operationName}`, GET takes
  `?query=...`; `Accept: text/html` or `{path}/playground` serves a
  self-contained offline playground (no CDN).

Limits: no subscriptions, interfaces/unions, SDL parsing, `@defer`/`@stream`,
or persisted queries. Queries execute fields sequentially.
