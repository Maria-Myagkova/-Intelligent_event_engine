from alembic import context
from app.config import settings
from app.db import Base
from app import models
from sqlalchemy import create_engine, pool

if context.is_offline_mode():
    context.configure(url=settings.database_url, target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    with create_engine(settings.database_url, poolclass=pool.NullPool, connect_args={'connect_timeout': 5}).connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()
