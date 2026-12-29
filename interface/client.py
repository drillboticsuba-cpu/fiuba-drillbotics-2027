"""OPC UA interface: the only gateway between our system and the simulator.

Typical usage:
    async with PlantInterface(cfg) as plant:
        await plant.write_safe_defaults()
        rtt = await plant.probe()             # link health, once per cycle
        values = await plant.read_all()
        await plant.write({"rpm_sp": 120})

Measurements arrive through an OPC UA subscription at `subscription_hz`
(decision D-006); with `subscription_hz: 0` every cycle reads them directly.
Every OPC UA or network failure is raised as LinkError, so the control loop has
one thing to catch: it trips to the safe state and calls reconnect().
"""
from __future__ import annotations

import asyncio
import time
from collections import deque

from asyncua import Client, ua

from interface.discovery import MissingSignals, discover, specs_from_config

# Failures that mean "the server is not answering" (asyncua raises a mix of these).
_LINK_FAILURES = (OSError, asyncio.TimeoutError, TimeoutError, ConnectionError, ua.UaError, RuntimeError)


class LinkError(RuntimeError):
    """The OPC UA server cannot be reached or stopped answering."""


class _SubscriptionCache:
    """Subscription handler: keeps the latest value of each signal and the raw samples of some."""

    def __init__(self, roles_by_node: dict, buffered: set[str], clock=time.monotonic):
        self.roles_by_node = roles_by_node
        self.buffered = buffered
        self.clock = clock
        self.values: dict[str, float] = {}
        self.samples: dict[str, deque] = {r: deque(maxlen=1000) for r in buffered}
        self.last_update: float | None = None

    def datachange_notification(self, node, val, data):     # called by asyncua (1.x and 3.x)
        role = self.roles_by_node.get(node.nodeid)
        if role is None:
            return
        self.values[role] = val
        self.last_update = self.clock()
        if role in self.buffered:
            self.samples[role].append(val)

    def status_change_notification(self, status):            # server-side subscription status
        pass


class PlantInterface:
    def __init__(self, cfg: dict, clock=time.monotonic):
        self.cfg = cfg
        self.clock = clock
        self.nodes = {}
        self.notes: list[str] = []
        self.specs = specs_from_config(cfg)
        link = cfg.get("link", {})
        self.subscription_hz = float(cfg.get("subscription_hz", 0) or 0)
        self.probe_timeout_s = float(link.get("probe_timeout_s", 0.5))
        self.buffered = set(link.get("buffered_signals", ["bit_rpm"]))
        self.client: Client | None = None
        self._sub = None
        self._cache: _SubscriptionCache | None = None
        self._vtypes: dict[str, ua.VariantType] = {}
        self.last_ok: float = clock()          # last time the server answered
        self.last_rtt_ms: float | None = None
        self.last_read_ms: float | None = None
        self.connected = False

    # ---------- connection ----------
    async def __aenter__(self):
        await self.connect()
        return self

    async def __aexit__(self, *exc):
        await self.close()                     # never raises: the server may already be gone

    async def connect(self) -> None:
        """Connect, discover the signals (D-WIS) and subscribe. Discovery errors propagate."""
        self.client = Client(url=self.cfg["endpoint"], timeout=self.cfg.get("timeout_s", 5))
        try:
            await self.client.connect()
        except _LINK_FAILURES as e:
            raise LinkError(f"cannot connect to {self.cfg['endpoint']}: {e!r}") from e
        try:
            self.nodes, self.notes = await discover(self.client.nodes.objects, self.specs)
            self._vtypes = {}
            if self.subscription_hz > 0:
                await self._subscribe()
        except MissingSignals:
            await self.close()
            raise
        except _LINK_FAILURES as e:
            await self.close()
            raise LinkError(f"connection lost during discovery: {e!r}") from e
        except BaseException:
            await self.close()
            raise
        self.connected = True
        self.last_ok = self.clock()

    async def _subscribe(self) -> None:
        period_ms = 1000.0 / self.subscription_hz
        roles = self.readable
        self._cache = _SubscriptionCache({self.nodes[r].nodeid: r for r in roles},
                                         self.buffered & set(roles), self.clock)
        self._sub = await self.client.create_subscription(period_ms, self._cache)
        for role in roles:                    # one call per node: asyncua 3.x takes a single node
            await self._sub.subscribe_data_change(self.nodes[role], sampling_interval=period_ms)

    async def close(self) -> None:
        """Close the session. Never raises and never waits long: the server may already be gone."""
        healthy = self.connected
        self.connected = False
        client, sub = self.client, self._sub
        self._sub = None
        self._cache = None
        if client is None:
            return
        if not healthy:
            # Dead link: drop the socket first, so the polite goodbye below fails at once
            # instead of waiting for timeouts (that would delay the reconnection).
            try:
                client.disconnect_socket()
            except Exception:
                pass
        try:
            if sub is not None and healthy:
                await asyncio.wait_for(sub.delete(), 2.0)
        except Exception:
            pass
        try:
            await asyncio.wait_for(client.disconnect(), 2.0 if healthy else 0.5)
        except Exception:
            pass

    async def reconnect(self) -> None:
        """Drop the old (broken) session and start a new one: rediscover + resubscribe. Raises LinkError."""
        self.connected = False
        await self.close()
        await self.connect()

    # ---------- link health ----------
    @property
    def link_age_s(self) -> float:
        """Seconds since the server last answered (probe, read, write or subscription data)."""
        last = self.last_ok
        if self._cache and self._cache.last_update:
            last = max(last, self._cache.last_update)
        return self.clock() - last

    async def probe(self) -> float | None:
        """Read the server clock (Server_ServerStatus_CurrentTime) and return the round trip in ms.

        Returns None if the server does not answer within `probe_timeout_s` (the
        supervisor trips once the link has been silent for longer than its
        timeout); raises LinkError if the connection is broken.
        """
        if not self.connected:
            raise LinkError("not connected")
        node = self.client.get_node(ua.NodeId(ua.ObjectIds.Server_ServerStatus_CurrentTime))
        t0 = time.perf_counter()
        try:
            await asyncio.wait_for(node.read_value(), self.probe_timeout_s)
        except (asyncio.TimeoutError, TimeoutError):
            self.last_rtt_ms = None
            return None
        except _LINK_FAILURES as e:
            self.connected = False
            raise LinkError(f"probe failed: {e!r}") from e
        self.last_rtt_ms = (time.perf_counter() - t0) * 1000.0
        self.last_ok = self.clock()
        return self.last_rtt_ms

    # ---------- measurements ----------
    @property
    def readable(self) -> list[str]:
        return [s.role for s in self.specs if not s.write and s.role in self.nodes]

    async def read_all(self) -> dict[str, float]:
        """Latest value of every discovered measurement (from the subscription, or read directly)."""
        if not self.connected:
            raise LinkError("not connected")
        t0 = time.perf_counter()
        cached = self._cache.values if self._cache else {}
        out = {r: cached[r] for r in self.readable if r in cached}
        missing = [r for r in self.readable if r not in out]
        try:
            for role in missing:          # direct-read mode, or the subscription has not reported yet
                out[role] = await asyncio.wait_for(self.nodes[role].read_value(), self.probe_timeout_s)
        except _LINK_FAILURES as e:
            self.connected = False
            raise LinkError(f"read failed: {e!r}") from e
        if missing:
            self.last_ok = self.clock()
        self.last_read_ms = (time.perf_counter() - t0) * 1000.0
        return out

    def take_samples(self, role: str) -> list[float]:
        """Every subscription sample of `role` since the last call (for SSI). Empty in direct-read mode."""
        if not self._cache or role not in self._cache.samples:
            return []
        q = self._cache.samples[role]
        values = list(q)
        q.clear()
        return values

    @property
    def sample_hz(self) -> float | None:
        """Rate of the samples given by take_samples(); None when not subscribed."""
        return self.subscription_hz if self._cache else None

    # ---------- set-points ----------
    async def write(self, setpoints: dict[str, float]) -> None:
        """Write set-points ALREADY authorized by the supervisor."""
        if not self.connected:
            raise LinkError("not connected")
        try:
            # One timeout for the whole write: a dead server must not stall the loop for long.
            await asyncio.wait_for(self._write(setpoints), self.probe_timeout_s)
        except _LINK_FAILURES as e:
            self.connected = False
            raise LinkError(f"write failed: {e!r}") from e
        self.last_ok = self.clock()

    async def _write(self, setpoints: dict[str, float]) -> None:
        for role, value in setpoints.items():
            node = self.nodes.get(role)
            if node is None:
                continue
            vtype = self._vtypes.get(role)
            if vtype is None:
                vtype = self._vtypes[role] = await node.read_data_type_as_variant_type()
            value = bool(value) if vtype == ua.VariantType.Boolean else float(value)
            # Pass the type separately (not a ua.Variant): asyncua 3.x rejects pre-built Variants.
            await node.write_value(value, vtype)

    async def write_safe_defaults(self) -> None:
        await self.write(self.cfg["safe_state"])
