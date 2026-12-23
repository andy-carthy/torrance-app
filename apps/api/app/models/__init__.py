"""Register all SQLAlchemy models so Base.metadata always resolves cross-schema FKs."""

from app.models import audit, fs, raw, ref, sidewinder, stp  # noqa: F401
