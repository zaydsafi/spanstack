# Blog seeders for `spanstack seed --seeder seeders:SEEDERS` run from
# examples/blog (the app also seeds starter posts on first run).
from spanstack_database import Seeder


class BlogSeeder(Seeder):
    def run(self, db):
        if db.table("authors").count() == 0:
            author_id = db.table("authors").insert({"name": "spanstack"})
            db.table("posts").insert(
                {
                    "title": "Welcome to Spanstack",
                    "body": "Build Anything. Connect Everything.",
                    "author_id": author_id,
                }
            )


SEEDERS = [BlogSeeder]
