import pytest
from spanstack_database import Database
from spanstack_orm import Model


@pytest.fixture()
def db():
    database = Database("sqlite:///:memory:")
    Model.set_database(database)
    yield database
    Model.set_database(None)
    Database.set_default(None)
    database.close()
