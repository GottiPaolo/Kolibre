from fastapi import Request

from .calibre.write_queue import CatalogWriter


def get_write_queue(request: Request) -> CatalogWriter:
    """Lo scrittore del catalogo (calibre/write_queue.CatalogWriter). Il nome
    resta quello di quando era una coda (fino alla tappa 1c del piano API):
    le rotte che lo ricevono si riscrivono con la tappa 3."""
    return request.app.state.write_queue
