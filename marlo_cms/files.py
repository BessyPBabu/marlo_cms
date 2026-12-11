import logging

from django.db import transaction

logger = logging.getLogger(__name__)


def delete_file_on_commit(field_file):
    """Remove a stored file once the row that owned it is really gone."""
    if not field_file:
        return
    name, storage = field_file.name, field_file.storage

    def _delete():
        try:
            storage.delete(name)
        except Exception:
            logger.exception("Could not delete stored file %s", name)

    transaction.on_commit(_delete)
