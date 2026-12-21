"""Create authors, posts and comments tables (Milestone 3 blog)."""


def up(schema):
    def authors(table):
        table.id()
        table.string("name", 60).unique()
        table.timestamps()

    def posts(table):
        table.id()
        table.string("title", 120)
        table.text("body")
        table.integer("author_id").nullable()
        table.foreign("author_id", "authors", on_delete="set null")
        table.timestamps()

    def comments(table):
        table.id()
        table.text("body")
        table.integer("post_id")
        table.integer("author_id").nullable()
        table.foreign("post_id", "posts", on_delete="cascade")
        table.foreign("author_id", "authors", on_delete="set null")
        table.timestamps()

    schema.create_table("authors", authors)
    schema.create_table("posts", posts)
    schema.create_table("comments", comments)


def down(schema):
    schema.drop_table("comments", if_exists=True)
    schema.drop_table("posts", if_exists=True)
    schema.drop_table("authors", if_exists=True)
