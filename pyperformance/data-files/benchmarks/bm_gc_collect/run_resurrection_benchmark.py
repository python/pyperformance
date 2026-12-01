"""Measure collection when a finalizer resurrects half the garbage."""

import gc

import pyperf

from run_self_lists_benchmark import create_self_lists


CYCLES = 100_000


class Rescuer:
    """A finalizer that retains half the self-list population.

    roots: Lists retained with this object.
    calls: Number of finalizer calls for the current population.
    holder: Preallocated external root slot receiving this object.
    """

    __slots__ = ("roots",)
    calls = 0
    holder = [None]

    def __init__(self, roots, first):
        """Own half the population and join its cyclic garbage.

        roots: List containing half the population.
        first: Selected self-list with a reserved second slot for this object.
        Return: None.
        """
        self.roots = roots
        first[1] = self

    def __del__(self):
        """Record finalization and retain this object in the external slot.

        Return: None.
        """
        Rescuer.calls += 1
        Rescuer.holder[0] = self


def check_resurrection(cycles):
    """Check finalization, ownership, and representative self-links.

    cycles: Number of lists created for this population.
    Return: None after checking the retained count and representative links.
    """
    rescuer = Rescuer.holder[0]
    if Rescuer.calls != 1 or type(rescuer) is not Rescuer:
        raise RuntimeError("finalizer did not retain exactly one Rescuer")
    roots = rescuer.roots
    if len(roots) != cycles // 2:
        raise RuntimeError("finalizer retained an unexpected number of lists")
    first = roots[0]
    if len(first) != 2 or first[0] is not first or first[1] is not rescuer:
        raise RuntimeError("rescued population lost its finalizer link")
    last = roots[-1]
    if last is not first and (len(last) != 1 or last[0] is not last):
        raise RuntimeError("rescued population lost a self-link")


def collect_population(cycles):
    """Measure reclamation of one population and release its rescued lists.

    cycles: Even number of lists, at least two.
    Return: Collection wall time in seconds needed to reclaim the unrescued half.
    Setup, validation, and final cleanup are excluded. Automatic GC is restored.
    """
    assert cycles >= 2 and cycles % 2 == 0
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
        if Rescuer.holder[0] is not None:
            raise RuntimeError("a prior rescued population is still retained")
        Rescuer.calls = 0
        roots = create_self_lists(cycles)
        # Reserve the link so the finalizer can join the cycle without allocating.
        roots[0].append(None)
        Rescuer(roots[:cycles // 2], roots[0])
        roots = None
        started = pyperf.perf_counter()
        collected = gc.collect()
        total_time = pyperf.perf_counter() - started
        check_resurrection(cycles)

        if collected == 0:
            # Older collectors defer all garbage after any resurrection.
            # Include the collection needed to finish the same reclamation work.
            started = pyperf.perf_counter()
            collected = gc.collect()
            total_time += pyperf.perf_counter() - started
            check_resurrection(cycles)
        expected = cycles // 2
        if type(collected) is not int or collected != expected:
            raise RuntimeError(f"collection reclaimed {collected} objects, expected {expected}")

        Rescuer.holder[0] = None
        cleanup = gc.collect()
        # The Rescuer and its roots list add two tracked objects.
        if type(cleanup) is not int or cleanup != expected + 2:
            raise RuntimeError(f"cleanup reclaimed {cleanup} objects, expected {expected + 2}")
        if Rescuer.calls != 1 or Rescuer.holder[0] is not None or gc.garbage:
            raise RuntimeError("cleanup repeated finalization or retained garbage")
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
    """Time repeated collections that resurrect half the self-lists.

    loops: Number of measured populations.
    Return: Total collection wall time in seconds.
    """
    total_time = 0.0
    for _ in range(loops):
        total_time += collect_population(CYCLES)
    return total_time


if __name__ == "__main__":
    runner = pyperf.Runner()
    runner.parse_args()
    runner.metadata["description"] = "GC collection with partial resurrection"
    runner.metadata["gc_cycles"] = CYCLES
    # Each worker proves the lifecycle on a small population before reporting timings.
    collect_population(2)
    runner.bench_time_func("gc_resurrection_partial", benchmark_collection)
