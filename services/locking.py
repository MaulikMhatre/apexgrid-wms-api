from contextlib import contextmanager
from django.db import transaction


@contextmanager
def atomic_warehouse_write():
    with transaction.atomic():
        yield
