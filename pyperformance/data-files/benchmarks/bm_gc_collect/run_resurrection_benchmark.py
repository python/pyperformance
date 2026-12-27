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

    def __init__(self, roots):
        """Own half the population and join its cyclic garbage.

        roots: Nonempty list containing half the population.
        Return: None.
        """
        self.roots = roots
        roots[0].append(self)

    def __del__(self):
        """Record finalization and retain this object in the external slot.

        Return: None.
        """
        Rescuer.calls += 1
        Rescuer.holder[0] = self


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
        Rescuer(roots[:cycles // 2])
        roots = None
        started = pyperf.perf_counter()
        collected = gc.collect()
        total_time = pyperf.perf_counter() - started

        expected = cycles // 2
        if Rescuer.calls != 1 or Rescuer.holder[0] is None:
            raise RuntimeError("finalizer did not retain exactly one Rescuer")
        if len(Rescuer.holder[0].roots) != expected:
            raise RuntimeError("finalizer retained an unexpected number of lists")

        if collected == 0:
            # Older collectors defer all garbage after any resurrection.
            # Include the collection needed to finish the same reclamation work.
            started = pyperf.perf_counter()
            collected = gc.collect()
            total_time += pyperf.perf_counter() - started
        if collected != expected:
            raise RuntimeError(f"collection reclaimed {collected} objects, expected {expected}")

        Rescuer.holder[0] = None
        cleanup = gc.collect()
        # The Rescuer and its roots list add two tracked objects.
        if cleanup != expected + 2:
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
    runner.metadata["description"] = "GC collection with partial resurrection"
    runner.metadata["gc_cycles"] = CYCLES
    runner.bench_time_func("gc_resurrection_partial", benchmark_collection)
