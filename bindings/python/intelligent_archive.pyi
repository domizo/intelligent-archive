from os import PathLike as _PathLike
from types import TracebackType as _TracebackType
from typing import Any as _Any, Literal as _Literal, final as _final

def open(path: str | _PathLike[str]) -> Archive: ...

@_final
class Archive:
    def __enter__(self, /) -> Archive: ...
    def __exit__(
        self,
        /,
        _exc_type: type[BaseException] | None,
        _exc_value: BaseException | None,
        _traceback: _TracebackType | None,
    ) -> None: ...
    def close(self, /) -> None: ...
    def list(
        self, /, *, prefix: str | None = None, after: str | None = None, limit: int = 100
    ) -> dict[str, _Any]: ...
    def read(self, /, path: str) -> bytes: ...
    def read_range(self, /, path: str, offset: int, length: int) -> bytes: ...
    def verify(self, /, *, full: bool = False) -> None: ...
    def search(
        self,
        /,
        query: str,
        *,
        mode: _Literal["auto", "metadata", "literal", "fulltext", "semantic", "hybrid"] = "auto",
        top_k: int = 10,
        prefix: str | None = None,
        extension: str | None = None,
        min_size: int | None = None,
        max_size: int | None = None,
        allow_fallback: bool = False,
        model: str | None = None,
    ) -> dict[str, _Any]: ...
