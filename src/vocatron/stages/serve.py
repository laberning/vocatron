"""What ``vocatron serve`` needs before the server starts: the checks of the start (ADR-0058).

The server itself is in ``vocatron.provider`` (an optional part with its own libraries); this
module holds what it is given and refuses a start that must not happen.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from vocatron.core.errors import UsageError
from vocatron.core.provider.auth import keys_from
from vocatron.core.provider.handover import consumer_path_problem
from vocatron.core.provider.serving import start_problem
from vocatron.stages.config import Config
from vocatron.stages.request import handover_folder
from vocatron.stages.stage import Engines


@dataclass(frozen=True)
class ServerSetup:
    """Everything a running provider server is given.

    Attributes:
        folder: The music folder it provides.
        config: The configuration (``provider.host``, ``provider.port`` and the rest).
        engines: The engines the songs are found and made with.
        keys: The API keys of the consumers, checked; empty only on a loopback address.
        timings: The file of the learnt speeds of this machine, as ``make`` uses it; ``None``
            estimates with the default speeds.
    """

    folder: Path
    config: Config
    engines: Engines
    keys: tuple[str, ...] = field(repr=False)  # never shown (ADR-0061)
    timings: Path | None = None

    @property
    def host(self) -> str:
        """The address the server listens on."""
        return self.config.provider.host

    @property
    def port(self) -> int:
        """The port the server listens on."""
        return self.config.provider.port


def prepare_server(
    folder: Path,
    config: Config,
    engines: Engines,
    environ: Mapping[str, str],
    timings: Path | None = None,
) -> ServerSetup:
    """Check the start of a server and return what it is given.

    Args:
        folder: The music folder.
        config: The configuration.
        engines: The engines.
        environ: The environment (for ``VOCATRON_PROVIDER_KEYS``).
        timings: The file of the learnt speeds (``ServerSetup.timings``).

    Raises:
        UsageError: If ``folder`` is not a folder, ``provider.handover`` is not set or is a
            folder ADR-0060 forbids (``handover_folder`` decides), ``provider.consumer_path`` is
            not an absolute path, a key is empty or holds a character outside printable
            ASCII, or there is no key and the server would listen on an address that is not a
            loopback address. The message never holds a key.
    """
    if engines.store.kind(folder) != "folder":
        raise UsageError(f"{folder} is not a folder")
    handover_folder(folder, config, engines.store)
    path_problem = consumer_path_problem(config.provider.consumer_path)
    if path_problem is not None:
        raise UsageError(path_problem)
    keys = keys_from(config.provider.keys, environ)
    problem = start_problem(config.provider.host, keys)
    if problem is not None:
        raise UsageError(problem)
    return ServerSetup(folder, config, engines, keys, timings)
