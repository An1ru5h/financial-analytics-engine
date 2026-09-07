from sqlalchemy.orm import declarative_base

# Single declarative base shared by every ORM model and by Alembic autogenerate.
Base = declarative_base()
