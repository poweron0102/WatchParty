import re


class MediaSourceError(Exception):
    """Base class for errors safe to translate at the transport boundary."""


class InvalidSourceConfiguration(MediaSourceError):
    pass


class SourceNotFound(MediaSourceError):
    pass


class SourceUnavailable(MediaSourceError):
    pass


_OPERATIONS = {
    "playback": "abrir a sessão de playback",
    "manifest": "baixar o manifesto",
    "license": "obter a licença",
    "segment": "baixar um segmento",
    "subtitle": "baixar a legenda",
    "authentication": "autenticar",
    "release": "liberar a sessão de playback",
}


def _token(value) -> str:
    return re.sub(r"[^a-z0-9_.-]", "", str(value or "").lower())[:40]


class UpstreamUnavailable(SourceUnavailable):
    """Safe, structured diagnostics from a remote playback worker."""

    RETRYABLE = frozenset({0, 420, 429})

    def __init__(self, *, status=0, operation="", retry_after=1, attempt=0, stage=""):
        self.status = int(status or 0)
        self.operation = _token(operation)
        self.retry_after = max(1, int(retry_after or 1))
        self.attempt = int(attempt or 0)
        self.stage = _token(stage)
        super().__init__(self.describe())

    @property
    def rate_limited(self) -> bool:
        return self.status in (420, 429)

    @property
    def retryable(self) -> bool:
        return self.status in self.RETRYABLE or self.status >= 500

    def summary(self) -> str:
        """Short form for progress messages: status and what was being done."""
        action = _OPERATIONS.get(self.operation, self.operation or "acessar a origem")
        return f"HTTP {self.status} ao {action}" if self.status else f"falha de rede ao {action}"

    def describe(self) -> str:
        action = _OPERATIONS.get(self.operation, self.operation or "acessar a origem")
        if self.rate_limited:
            reason = (f"a Crunchyroll recusou o pedido ao {action} por excesso de sessões "
                      f"ou requisições (HTTP {self.status})")
        elif self.status in (401, 403):
            reason = f"acesso negado pela Crunchyroll ao {action} (HTTP {self.status})"
        elif self.status >= 500:
            reason = f"erro na Crunchyroll ao {action} (HTTP {self.status})"
        elif self.status:
            reason = f"falha ao {action} (HTTP {self.status})"
        else:
            reason = f"falha de rede ao {action}"
        details = []
        if self.stage:
            details.append(f"etapa {self.stage}")
        if self.attempt:
            details.append(f"{self.attempt} tentativa(s)")
        if self.retryable:
            details.append(f"tente novamente em ~{self.retry_after}s")
        return reason + (f" — {', '.join(details)}" if details else "")


class CollectionNotFound(MediaSourceError):
    pass


class MediaItemNotFound(MediaSourceError):
    pass


class ResourceNotFound(MediaSourceError):
    pass


class InvalidByteRange(MediaSourceError):
    pass


class SourceReadError(MediaSourceError):
    pass
