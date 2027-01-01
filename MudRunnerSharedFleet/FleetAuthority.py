"""Host-side coordination for a private shared fleet.

The caller supplies authenticated lobby members. The game adapter is responsible
for actually stopping a vehicle before reporting its latest state as retired.
"""

from dataclasses import dataclass, replace
from math import isfinite
from threading import Lock


class FleetConflict(RuntimeError):
    """The operation no longer matches an available vehicle or current lease."""


@dataclass(frozen=True)
class AddonState:
    asset: str
    parent_frame: str
    transform: tuple[float, ...]
    fuel_liters: float
    repairs: int
    extra_parents: tuple[str, ...] = ()


@dataclass(frozen=True)
class TruckState:
    vehicle_class: str
    transform: tuple[float, ...]
    fuel_liters: float
    damage: int
    addons: tuple[AddonState, ...]


@dataclass(frozen=True)
class Vehicle:
    simulator: str
    revision: int
    generation: int = 0
    driver: str | None = None
    rope_peer: str | None = None
    snapshot: TruckState | None = None


@dataclass(frozen=True)
class Reservation:
    ticket: int
    requester: str
    target: str
    current_simulator: str
    target_generation: int
    companion: str | None
    winch: bool
    retired_revision: int | None = None
    returning: bool = False
    retired_snapshot: TruckState | None = None


class FleetAuthority:
    def __init__(self, lobby_members):
        self._members = frozenset(lobby_members)
        if not self._members:
            raise ValueError("The fleet needs at least one authenticated lobby member.")
        self._vehicles: dict[str, Vehicle] = {}
        self._owners: dict[str, str] = {}
        self._reservations: dict[int, Reservation] = {}
        self._completed_returns: dict[str, tuple[int, Vehicle]] = {}
        self._reserved: set[str] = set()
        self._next_ticket = 1
        self._lock = Lock()

    def register_parked(self, actor: str, vehicle: str, revision: int, *, snapshot: TruckState | None = None) -> Vehicle:
        self._member(actor)
        self._revision(revision, 0)
        if snapshot is not None:
            self._snapshot(snapshot)
        with self._lock:
            if not vehicle or vehicle in self._vehicles:
                raise FleetConflict("The shared vehicle ID is already in use.")
            state = Vehicle(actor, revision, snapshot=snapshot)
            self._vehicles[vehicle] = state
            self._owners[vehicle] = actor
            return state

    def state(self, vehicle: str) -> Vehicle:
        with self._lock:
            return self._vehicle(vehicle)

    def reserve_seat(self, actor: str, vehicle: str, generation: int) -> Reservation:
        self._member(actor)
        with self._lock:
            if any(request.requester == actor and not request.winch
                   for request in self._reservations.values()):
                raise FleetConflict("The member already has a pending seat change.")
            state = self._parked(vehicle, generation)
            previous = next((name for name, truck in self._vehicles.items()
                             if truck.driver == actor), None)
            if previous is not None:
                self._unreserved(previous)
                if self._vehicles[previous].rope_peer is not None:
                    raise FleetConflict("The current winch link must be released by the game before switching seats.")
            return self._reserve(actor, vehicle, state, previous, winch=False)

    def reserve_winch(self, actor: str, source: str, source_generation: int,
                      target: str, target_generation: int) -> Reservation:
        self._member(actor)
        with self._lock:
            if source == target:
                raise FleetConflict("The two ends of the winch must be different trucks.")
            target_state = self._parked(target, target_generation)
            self._unreserved(source)
            current = self._vehicle(source)
            if (current.simulator != actor or current.driver != actor
                    or current.generation != source_generation or current.rope_peer is not None):
                raise FleetConflict("The source truck does not have the requester's current driving lease.")
            return self._reserve(actor, target, target_state, source, winch=True)

    def reserve_return(self, actor: str, vehicle: str, generation: int) -> Reservation:
        """Lock a parked loan until the original owner's adapter restores it."""
        self._member(actor)
        with self._lock:
            state = self._parked(vehicle, generation)
            owner = self._owners[vehicle]
            if actor not in (owner, state.simulator) or owner == state.simulator:
                raise FleetConflict("The vehicle must be on loan to another authenticated member.")
            return self._reserve(owner, vehicle, state, None, winch=False, returning=True)

    def acknowledge_retirement(self, actor: str, ticket: int, generation: int, revision: int,
                               *, snapshot: TruckState | None = None) -> None:
        """Record the previous simulator's acknowledgement after native retirement."""
        self._member(actor)
        with self._lock:
            request = self._reservation(ticket)
            if (actor != request.current_simulator or actor == request.requester
                    or generation != request.target_generation or request.retired_revision is not None):
                raise FleetConflict("Retirement does not match the previous simulator and current request.")
            current = self._vehicles[request.target]
            self._revision(revision, current.revision)
            if request.returning and snapshot is None:
                raise FleetConflict("Returning a vehicle requires its final native snapshot.")
            if snapshot is not None:
                self._snapshot(snapshot, current.snapshot)
            self._reservations[ticket] = replace(request, retired_revision=revision, retired_snapshot=snapshot)

    def return_state(self, actor: str, ticket: int) -> tuple[int, TruckState]:
        """Give the original owner the state to apply to its local vehicle."""
        self._member(actor)
        with self._lock:
            request = self._return_request(actor, ticket)
            return request.retired_revision, request.retired_snapshot

    def complete_return(self, actor: str, ticket: int, applied_revision: int) -> Vehicle:
        """Restore the owner's lease after its adapter applies the frozen state."""
        self._member(actor)
        self._revision(applied_revision, 0)
        with self._lock:
            if ticket not in self._reservations:
                for vehicle, (completed_ticket, state) in self._completed_returns.items():
                    if (completed_ticket == ticket and self._owners[vehicle] == actor
                            and state.revision == applied_revision):
                        return state
                raise FleetConflict("Unknown or completed return.")
            request = self._return_request(actor, ticket)
            if applied_revision != request.retired_revision:
                raise FleetConflict("The restored revision differs from the retired revision.")
            state = Vehicle(actor, applied_revision, request.target_generation + 1,
                            snapshot=request.retired_snapshot)
            self._vehicles[request.target] = state
            self._completed_returns[request.target] = (ticket, state)
            self._release(request)
            return state

    def cancel_return(self, actor: str, ticket: int) -> None:
        """Allow the borrower to cancel while it still simulates the truck."""
        self._member(actor)
        with self._lock:
            request = self._reservation(ticket)
            if not request.returning or request.current_simulator != actor or request.retired_revision is not None:
                raise FleetConflict("The borrower can only cancel before retirement.")
            self._release(request)

    def commit(self, actor: str, ticket: int, previous_revision: int | None = None,
               *, previous_snapshot: TruckState | None = None) -> Vehicle:
        self._member(actor)
        with self._lock:
            request = self._reservation(ticket)
            if actor != request.requester:
                raise FleetConflict("Only the requesting member can commit this reservation.")
            if request.returning:
                raise FleetConflict("The original owner must apply the return snapshot first.")
            if request.current_simulator != actor and request.retired_revision is None:
                raise FleetConflict("The previous simulator has not acknowledged retirement.")

            old = self._vehicles[request.target]
            revision = request.retired_revision if request.retired_revision is not None else old.revision
            if request.companion is not None:
                companion = self._vehicles[request.companion]
                if request.winch:
                    self._vehicles[request.companion] = replace(
                        companion, generation=companion.generation + 1, rope_peer=request.target)
                else:
                    self._revision(previous_revision, companion.revision)
                    if previous_snapshot is not None:
                        self._snapshot(previous_snapshot, companion.snapshot)
                    self._vehicles[request.companion] = replace(
                        companion, revision=previous_revision, generation=companion.generation + 1,
                        driver=None, snapshot=previous_snapshot or companion.snapshot)

            current = Vehicle(actor, revision, old.generation + 1,
                              driver=None if request.winch else actor,
                              rope_peer=request.companion if request.winch else None,
                              snapshot=request.retired_snapshot or old.snapshot)
            self._vehicles[request.target] = current
            self._release(request)
            return current

    def park(self, actor: str, vehicle: str, generation: int, revision: int,
             *, snapshot: TruckState | None = None) -> Vehicle:
        self._member(actor)
        with self._lock:
            self._unreserved(vehicle)
            current = self._vehicle(vehicle)
            if (current.simulator != actor or current.driver != actor
                    or current.generation != generation or current.rope_peer is not None):
                raise FleetConflict("The parking update does not match an unlinked driving lease.")
            self._revision(revision, current.revision)
            if snapshot is not None:
                self._snapshot(snapshot, current.snapshot)
            parked = replace(current, revision=revision, generation=generation + 1, driver=None,
                             snapshot=snapshot or current.snapshot)
            self._vehicles[vehicle] = parked
            return parked

    def detach(self, actor: str, source: str, generation: int, target_revision: int,
               *, target_snapshot: TruckState | None = None) -> Vehicle:
        self._member(actor)
        with self._lock:
            self._unreserved(source)
            front = self._vehicle(source)
            if (front.simulator != actor or front.driver != actor
                    or front.generation != generation or front.rope_peer is None):
                raise FleetConflict("The winch release does not match the current driving lease.")
            target = front.rope_peer
            self._unreserved(target)
            rear = self._vehicle(target)
            self._revision(target_revision, rear.revision)
            if target_snapshot is not None:
                self._snapshot(target_snapshot, rear.snapshot)
            self._vehicles[source] = replace(front, generation=generation + 1, rope_peer=None)
            parked = replace(rear, revision=target_revision, generation=rear.generation + 1, rope_peer=None,
                             snapshot=target_snapshot or rear.snapshot)
            self._vehicles[target] = parked
            return parked

    def _parked(self, vehicle: str, generation: int) -> Vehicle:
        self._unreserved(vehicle)
        current = self._vehicle(vehicle)
        if current.generation != generation or current.driver is not None or current.rope_peer is not None:
            raise FleetConflict("The requested vehicle is no longer parked at that generation.")
        return current

    def _reserve(self, actor, target, current, companion, *, winch, returning=False):
        ticket = self._next_ticket
        self._next_ticket += 1
        request = Reservation(ticket, actor, target, current.simulator, current.generation,
                              companion, winch, returning=returning)
        self._reservations[ticket] = request
        self._reserved.add(target)
        if companion is not None:
            self._reserved.add(companion)
        return request

    def _release(self, request):
        del self._reservations[request.ticket]
        self._reserved.remove(request.target)
        if request.companion is not None:
            self._reserved.remove(request.companion)

    def _member(self, actor):
        if actor not in self._members:
            raise FleetConflict("The actor is not authenticated in this fleet session.")

    def _vehicle(self, vehicle):
        if vehicle not in self._vehicles:
            raise FleetConflict("Unknown shared vehicle.")
        return self._vehicles[vehicle]

    def _reservation(self, ticket):
        if ticket not in self._reservations:
            raise FleetConflict("Unknown or completed reservation.")
        return self._reservations[ticket]

    def _return_request(self, actor, ticket):
        request = self._reservation(ticket)
        if (not request.returning or request.requester != actor
                or request.retired_revision is None or request.retired_snapshot is None):
            raise FleetConflict("The owner's return snapshot is unavailable.")
        return request

    def _unreserved(self, vehicle):
        if vehicle in self._reserved:
            raise FleetConflict("The vehicle already participates in an unfinished operation.")

    @staticmethod
    def _revision(value, minimum):
        if type(value) is not int or value < minimum:
            raise FleetConflict("The native state revision is missing or outdated.")

    @staticmethod
    def _snapshot(state, previous=None):
        def finite_float(value):
            return type(value) in (int, float) and abs(value) <= 3.402823466e38 and isfinite(value)

        def valid_pose(transform):
            return (isinstance(transform, tuple) and len(transform) == 16
                    and all(map(finite_float, transform))
                    and transform[3::4] == (0, 0, 0, 1))

        def valid_fuel(value):
            return finite_float(value) and value >= 0

        def valid_name(value):
            return isinstance(value, str) and bool(value.strip()) and "\0" not in value

        if (not isinstance(state, TruckState) or not valid_name(state.vehicle_class)
                or (previous is not None and state.vehicle_class != previous.vehicle_class)
                or not valid_pose(state.transform) or not valid_fuel(state.fuel_liters)
                or type(state.damage) is not int or state.damage < 0 or not isinstance(state.addons, tuple)):
            raise FleetConflict("Invalid or incompatible native truck snapshot.")
        for addon in state.addons:
            if (not isinstance(addon, AddonState) or not valid_name(addon.asset) or not valid_name(addon.parent_frame)
                    or not valid_pose(addon.transform) or not valid_fuel(addon.fuel_liters)
                    or type(addon.repairs) is not int or addon.repairs < 0
                    or not isinstance(addon.extra_parents, tuple) or not all(map(valid_name, addon.extra_parents))):
                raise FleetConflict("Invalid add-on in the native truck snapshot.")
