"""Exercise the shared-fleet host with two simulated lobby members."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import TestCase, main

from FleetAuthority import FleetAuthority, FleetConflict, Vehicle


class FleetAuthorityTests(TestCase):
    def setUp(self):
        self.fleet = FleetAuthority(("host", "guest"))
        self.fleet.register_parked("host", "truck-a", 4)
        self.fleet.register_parked("guest", "truck-b", 8)

    def test_either_member_can_take_the_other_members_parked_truck(self):
        fleet = self.fleet
        with self.assertRaises(FleetConflict):
            fleet.reserve_seat("outsider", "truck-a", 0)
        request = fleet.reserve_seat("guest", "truck-a", 0)
        with self.assertRaises(FleetConflict):
            fleet.commit("guest", request.ticket)
        self.assertEqual(fleet.state("truck-a"), Vehicle("host", 4))

        for actor, generation, revision in (("guest", 0, 5), ("host", 1, 5), ("host", 0, 3)):
            with self.subTest(actor=actor, generation=generation, revision=revision):
                with self.assertRaises(FleetConflict):
                    fleet.acknowledge_retirement(actor, request.ticket, generation, revision)

        fleet.acknowledge_retirement("host", request.ticket, 0, 5)
        with self.assertRaises(FleetConflict):
            fleet.commit("host", request.ticket)
        self.assertEqual(fleet.commit("guest", request.ticket), Vehicle("guest", 5, 1, "guest"))
        with self.assertRaises(FleetConflict):
            fleet.commit("guest", request.ticket)
        with self.assertRaises(FleetConflict):
            fleet.reserve_seat("host", "truck-a", 1)

        self.assertEqual(fleet.park("guest", "truck-a", 1, 6), Vehicle("guest", 6, 2))
        with self.assertRaises(FleetConflict):
            fleet.reserve_seat("host", "truck-a", 1)
        request = fleet.reserve_seat("host", "truck-a", 2)
        fleet.acknowledge_retirement("guest", request.ticket, 2, 7)
        self.assertEqual(fleet.commit("host", request.ticket), Vehicle("host", 7, 3, "host"))

    def test_simultaneous_requests_grant_one_seat(self):
        fleet = self.fleet
        same_time = Barrier(2, timeout=5)

        def claim(actor):
            same_time.wait()
            try:
                return fleet.reserve_seat(actor, "truck-a", 0)
            except FleetConflict:
                return None

        with ThreadPoolExecutor(max_workers=2) as workers:
            requests = list(filter(None, workers.map(claim, ("host", "guest"))))

        self.assertEqual(len(requests), 1)
        request = requests[0]
        if request.requester == "guest":
            fleet.acknowledge_retirement("host", request.ticket, 0, 4)
        state = fleet.commit(request.requester, request.ticket)
        self.assertEqual(state.driver, request.requester)
        self.assertEqual(state.generation, 1)

    def test_seat_change_parks_previous_truck_at_its_latest_revision(self):
        fleet = self.fleet
        request = fleet.reserve_seat("host", "truck-a", 0)
        with self.assertRaises(FleetConflict):
            fleet.reserve_seat("host", "truck-b", 0)
        fleet.commit("host", request.ticket)

        request = fleet.reserve_seat("host", "truck-b", 0)
        fleet.acknowledge_retirement("guest", request.ticket, 0, 9)
        with self.assertRaises(FleetConflict):
            fleet.park("host", "truck-a", 1, 5)
        with self.assertRaises(FleetConflict):
            fleet.commit("host", request.ticket, previous_revision=3)
        self.assertEqual(fleet.state("truck-a"), Vehicle("host", 4, 1, "host"))

        self.assertEqual(fleet.commit("host", request.ticket, previous_revision=5),
                         Vehicle("host", 9, 1, "host"))
        self.assertEqual(fleet.state("truck-a"), Vehicle("host", 5, 2))

    def test_winch_keeps_both_endpoints_under_one_simulator_until_detach(self):
        fleet = self.fleet
        seat = fleet.reserve_seat("host", "truck-a", 0)
        fleet.commit("host", seat.ticket)
        request = fleet.reserve_winch("host", "truck-a", 1, "truck-b", 0)
        with self.assertRaises(FleetConflict):
            fleet.reserve_seat("guest", "truck-b", 0)
        with self.assertRaises(FleetConflict):
            fleet.commit("host", request.ticket)
        self.assertIsNone(fleet.state("truck-a").rope_peer)
        self.assertEqual(fleet.state("truck-b"), Vehicle("guest", 8))

        fleet.acknowledge_retirement("guest", request.ticket, 0, 9)
        self.assertEqual(fleet.commit("host", request.ticket),
                         Vehicle("host", 9, 1, rope_peer="truck-a"))
        self.assertEqual(fleet.state("truck-a"), Vehicle("host", 4, 2, "host", "truck-b"))
        with self.assertRaises(FleetConflict):
            fleet.reserve_seat("guest", "truck-b", 1)
        with self.assertRaises(FleetConflict):
            fleet.detach("host", "truck-a", 1, 10)
        with self.assertRaises(FleetConflict):
            fleet.detach("host", "truck-a", 2, 8)

        self.assertEqual(fleet.detach("host", "truck-a", 2, 10), Vehicle("host", 10, 2))
        self.assertEqual(fleet.state("truck-a"), Vehicle("host", 4, 3, "host"))
        seat = fleet.reserve_seat("guest", "truck-b", 2)
        fleet.acknowledge_retirement("host", seat.ticket, 2, 11)
        self.assertEqual(fleet.commit("guest", seat.ticket), Vehicle("guest", 11, 3, "guest"))


if __name__ == "__main__":
    main()
