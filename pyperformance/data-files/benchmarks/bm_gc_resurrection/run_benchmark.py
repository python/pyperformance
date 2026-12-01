"""Measure collection when a finalizer resurrects part of the garbage."""

import gc

import pyperf


CYCLES = 5_000
RING_SIZE = 21


class Node:
    """A ring member with a version-independent tracked-object count.

    next: Next ring member.
    prev: Previous ring member.
    __weakref__: Preserve weakref-capable nodes without creating callbacks.
    """

    __slots__ = ("next", "prev", "__weakref__")

    def __init__(self):
        """Create an unlinked ring member.

        Return: None.
        """
        self.next = None
        self.prev = None


class Rescuer(Node):
    """A ring member whose finalizer retains half the fixture rings.

    payload: List of ring roots retained with this object.
    calls: Number of finalizer calls for the current population.
    holder: Preallocated external root slot receiving this object.
    """

    __slots__ = ("payload",)
    calls = 0
    holder = [None]

    def __init__(self, payload):
        """Create an unlinked member carrying the selected roots.

        payload: List of ring roots to retain during finalization.
        Return: None.
        """
        super().__init__()
        self.payload = payload

    def __del__(self):
        """Record finalization and retain this object in the external slot.

        Return: None.
        """
        Rescuer.calls += 1
        Rescuer.holder[0] = self


def create_cycles(cycles):
    """Create independent bidirectional rings.

    cycles: Number of rings, each containing RING_SIZE nodes.
    Return: List holding one root for every ring.
    """
    roots = []
    for _ in range(cycles):
        first = Node()
        previous = first
        for _ in range(RING_SIZE - 1):
            node = Node()
            previous.next = node
            node.prev = previous
            previous = node
        previous.next = first
        first.prev = previous
        roots.append(first)
    return roots


def prepare_collection(cycles):
    """Create a rooted graph whose finalizer will retain half its rings.

    cycles: Even number of rings, at least two.
    Return: Construction roots holding every ring.
    """
    assert cycles >= 2 and cycles % 2 == 0
    if Rescuer.holder[0] is not None:
        raise RuntimeError("a prior rescued graph is still retained")
    Rescuer.calls = 0
    roots = create_cycles(cycles)
    rescuer = Rescuer(roots[:cycles // 2])
    first = roots[0]
    successor = first.next
    first.next = rescuer
    rescuer.prev = first
    rescuer.next = successor
    successor.prev = rescuer
    return roots


def check_rescued_graph(cycles, complete):
    """Check finalization, ownership, and selected links in the rescued graph.

    cycles: Number of rings created for this population.
    complete: Whether to inspect every retained ring instead of local links.
    Return: Expected number of original ring nodes retained.
    """
    if Rescuer.calls != 1:
        raise RuntimeError(f"observed {Rescuer.calls} finalizers, expected 1")
    rescuer = Rescuer.holder[0]
    if type(rescuer) is not Rescuer:
        raise RuntimeError("finalizer did not retain its Rescuer")
    roots = rescuer.payload
    selected = cycles // 2
    if type(roots) is not list or len(roots) != selected:
        raise RuntimeError("rescued payload has an unexpected type or size")
    if rescuer.next.prev is not rescuer or rescuer.prev.next is not rescuer:
        raise RuntimeError("rescued graph lost a link beside its Rescuer")

    if complete:
        rescuer_visits = 0
        for index, root in enumerate(roots):
            current = root
            ring_size = RING_SIZE + 1 if index == 0 else RING_SIZE
            for _ in range(ring_size):
                if current.next.prev is not current or current.prev.next is not current:
                    raise RuntimeError("rescued graph lost a ring link")
                rescuer_visits += current is rescuer
                current = current.next
            if current is not root:
                raise RuntimeError("rescued ring has an unexpected size")
        if rescuer_visits != 1:
            raise RuntimeError("rescued graph has an unexpected Rescuer count")
    return selected * RING_SIZE


def collect_population(cycles, complete):
    """Measure reclamation of one population and release its rescued objects.

    cycles: Even number of rings in the population, at least two.
    complete: Whether to inspect every rescued ring outside timing.
    Return: Wall time spent in collections needed to reclaim unrescued garbage.
    Setup, validation, and final cleanup are excluded. Automatic GC is restored.
    """
    get_debug = getattr(gc, "get_debug", None)
    if get_debug is not None and get_debug():
        raise RuntimeError("benchmark requires GC debug flags to be disabled")
    was_enabled = gc.isenabled()
    roots = None
    needs_cleanup = True
    try:
        gc.disable()
        gc.collect()
        if gc.garbage:
            raise RuntimeError("benchmark starts with uncollectable garbage")
        roots = prepare_collection(cycles)
        roots = None
        started = pyperf.perf_counter()
        collected = gc.collect()
        total_time = pyperf.perf_counter() - started
        if type(collected) is not int:
            raise RuntimeError("benchmark requires gc.collect() to report an integer reclamation count")

        rescued_nodes = check_rescued_graph(cycles, complete)
        expected_collected = cycles * RING_SIZE - rescued_nodes
        # The Rescuer and its payload list add two tracked objects.
        expected_cleanup = rescued_nodes + 2

        if collected == 0:
            # Older collectors defer the whole set when any object resurrects.
            # Include the collection needed to finish the same reclamation work.
            started = pyperf.perf_counter()
            collected = gc.collect()
            total_time += pyperf.perf_counter() - started
            check_rescued_graph(cycles, False)
        if type(collected) is not int or collected != expected_collected:
            raise RuntimeError(f"collection reclaimed {collected} objects, expected {expected_collected}")

        Rescuer.holder[0] = None
        cleanup = gc.collect()
        if type(cleanup) is not int or cleanup != expected_cleanup:
            raise RuntimeError(f"cleanup reclaimed {cleanup} objects, expected {expected_cleanup}")
        if Rescuer.calls != 1:
            raise RuntimeError(f"observed {Rescuer.calls} finalizers, expected 1")
        if Rescuer.holder[0] is not None or gc.garbage:
            raise RuntimeError("cleanup retained a graph or uncollectable garbage")
        needs_cleanup = False
        return total_time
    finally:
        try:
            roots = None
            Rescuer.holder[0] = None
            if needs_cleanup:
                gc.collect()
        finally:
            Rescuer.holder[0] = None
            if was_enabled:
                gc.enable()
            else:
                gc.disable()


def benchmark_collection(loops):
    """Time repeated collections that resurrect half the fixture rings.

    loops: Number of measured populations.
    Return: Total collection wall time in seconds.
    """
    total_time = 0.0
    for _ in range(loops):
        total_time += collect_population(CYCLES, False)
    return total_time


if __name__ == "__main__":
    runner = pyperf.Runner()
    runner.parse_args()
    runner.metadata["description"] = "GC collection with partial resurrection"
    runner.metadata["gc_cycles"] = CYCLES
    runner.metadata["gc_nodes"] = CYCLES * RING_SIZE
    runner.metadata["gc_callback_mode"] = "partial"
    # Each worker proves the lifecycle on a small graph before reporting timings.
    collect_population(2, True)
    runner.bench_time_func("gc_resurrection_partial", benchmark_collection)
