"""
Ways to diff types which will never implement `__diff__` themselves.

Nothing here needs the cooperation of the type being diffed, which is
the point -- `int` is not going to grow a `__diff__` any time soon, and
neither is anyone else's library.
"""

from __future__ import annotations

from collections import Counter, OrderedDict
from collections.abc import Mapping, Sequence, Set
from dataclasses import fields as dataclass_fields, is_dataclass
from itertools import zip_longest
from types import FunctionType, MappingProxyType, NotImplementedType
from typing import TYPE_CHECKING, Any

from attrs import fields as attrs_fields, has as is_attrs_class

from diff._differences import (
    DifferentOrder,
    DifferentTypes,
    Nested,
    OnlyInOne,
    OnlyInTwo,
    Text,
    Uncommon,
    Unequal,
    _common_prefix_length,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from diff._diff import Differ
    from diff._protocols import Difference, Implementation

#: Sequence types which are far better served by diffing them whole.
_NOT_REALLY_SEQUENCES = (str, bytes, bytearray, memoryview)

#: Sentinel distinguishing a missing value from `None`.
_MISSING = object()


def strings(
    differ: Differ,
    one: Any,
    two: Any,
) -> Difference | NotImplementedType | None:
    """
    Diff two strings, line by line if there is more than one of them.

    A one-line string gets shown whole rather than as a line diff, which
    would just be both strings again with markers in front of them, and
    which reads particularly badly nested inside a larger difference.
    """
    if not isinstance(one, str) or not isinstance(two, str):
        return NotImplemented
    if one == two:
        return None
    if str.__eq__(one, two) is True:
        return NotImplemented

    if (
        len(one.splitlines()) <= 1
        and len(two.splitlines()) <= 1
        and not _common_prefix_length(one, two)
    ):
        return Unequal(one=one, two=two)
    return Text(one=one, two=two)


def ordered_dicts(
    differ: Differ,
    one: Any,
    two: Any,
) -> Difference | NotImplementedType | None:
    """
    Diff two `OrderedDict` instances, accounting for key order.
    """
    if not isinstance(one, OrderedDict) or not isinstance(two, OrderedDict):
        return NotImplemented
    difference = mappings(differ, one, two)
    if difference is not None:
        return difference
    if list(one) != list(two):
        return DifferentOrder(one=one, two=two)
    return None


def counters(
    differ: Differ,
    one: Any,
    two: Any,
) -> Difference | NotImplementedType | None:
    """
    Diff two `Counter` instances, treating missing keys as zero.
    """
    if not isinstance(one, Counter) or not isinstance(two, Counter):
        return NotImplemented

    differences: list[tuple[str, Difference]] = []
    if differ._strict_types:
        one_keys = {key: key for key in one}
        two_keys = {key: key for key in two}
        for key, count in one.items():
            other_key = _matching_key(differ, key, two_keys)
            other_count = 0 if other_key is _MISSING else two[other_key]
            difference = differ(count, other_count)
            if difference is not None:
                differences.append((f"[{key!r}]", difference))

        for key, count in two.items():
            if _matching_key(differ, key, one_keys) is _MISSING:
                difference = differ(0, count)
                if difference is not None:
                    differences.append((f"[{key!r}]", difference))
    else:
        for key, count in one.items():
            difference = differ(count, two[key])
            if difference is not None:
                differences.append((f"[{key!r}]", difference))

        for key, count in two.items():
            if key not in one:
                difference = differ(0, count)
                if difference is not None:
                    differences.append((f"[{key!r}]", difference))

    if not differences:
        return None
    return Nested(differences=differences)


def ranges(
    differ: Differ,
    one: Any,
    two: Any,
) -> Difference | NotImplementedType | None:
    """
    Diff two `range` objects in O(1) without materializing their elements.
    """
    if not isinstance(one, range) or not isinstance(two, range):
        return NotImplemented
    if one == two:
        return None
    return Unequal(one=one, two=two)


def mappings(
    differ: Differ,
    one: Any,
    two: Any,
) -> Difference | NotImplementedType | None:
    """
    Diff two mappings key by key, recursing into their values.
    """
    if not isinstance(one, Mapping) or not isinstance(two, Mapping):
        return NotImplemented

    differences: list[tuple[str, Difference]] = []

    if differ._strict_types:
        one_keys = {key: key for key in one}
        two_keys = {key: key for key in two}
        for key, value in one.items():
            accessor = f"[{key!r}]"
            other_key = _matching_key(differ, key, two_keys)
            if other_key is _MISSING:
                differences.append((accessor, OnlyInOne(value=value)))
            else:
                difference = differ(value, two[other_key])
                if difference is not None:
                    differences.append((accessor, difference))

        differences.extend(
            (f"[{key!r}]", OnlyInTwo(value=value))
            for key, value in two.items()
            if _matching_key(differ, key, one_keys) is _MISSING
        )
    else:
        for key, value in one.items():
            accessor = f"[{key!r}]"
            if key not in two:
                differences.append((accessor, OnlyInOne(value=value)))
            else:
                difference = differ(value, two[key])
                if difference is not None:
                    differences.append((accessor, difference))

        differences.extend(
            (f"[{key!r}]", OnlyInTwo(value=value))
            for key, value in two.items()
            if key not in one
        )

    if not differences:
        return None
    return Nested(differences=differences)


def sets(
    differ: Differ,
    one: Any,
    two: Any,
) -> Difference | NotImplementedType | None:
    """
    Diff two unordered collections by what each has to itself.
    """
    if not isinstance(one, Set) or not isinstance(two, Set):
        return NotImplemented
    try:
        if differ._strict_types:
            only_one = _strict_set_difference(differ, one, two)
            only_two = _strict_set_difference(differ, two, one)
        else:
            only_one, only_two = one - two, two - one
    except TypeError:
        return NotImplemented
    if not only_one and not only_two:
        return None
    return Uncommon(one=only_one, two=only_two)


def sequences(
    differ: Differ,
    one: Any,
    two: Any,
) -> Difference | NotImplementedType | None:
    """
    Diff two sequences element by element, recursing into their elements.

    Sequences of incompatible types simply differ by type, since no
    element-by-element story would explain why they aren't equal.
    """
    if not isinstance(one, Sequence) or not isinstance(two, Sequence):
        return NotImplemented
    if isinstance(one, _NOT_REALLY_SEQUENCES) or isinstance(
        two,
        _NOT_REALLY_SEQUENCES,
    ):
        return NotImplemented

    if type(one).__eq__ is object.__eq__ or type(two).__eq__ is object.__eq__:
        return NotImplemented

    if not _sequences_comparable(one, two):
        return DifferentTypes(one=one, two=two)

    names = _namedtuple_fields(one, two)
    differences: list[tuple[str, Difference]] = []
    for index, (first, second) in enumerate(
        zip_longest(one, two, fillvalue=_MISSING),
    ):
        accessor = f".{names[index]}" if names is not None else f"[{index}]"
        if first is _MISSING:
            differences.append((accessor, OnlyInTwo(value=second)))
        elif second is _MISSING:
            differences.append((accessor, OnlyInOne(value=first)))
        else:
            difference = differ(first, second)
            if difference is not None:
                differences.append((accessor, difference))

    if not differences:
        return None
    return Nested(differences=differences)


def fields(
    differ: Differ,
    one: Any,
    two: Any,
) -> Difference | NotImplementedType | None:
    """
    Diff two `attrs` or `dataclasses` instances field by field.
    """
    if type(one) is not type(two):
        return NotImplemented

    comparable = _comparable_fields(type(one))
    if comparable is None:
        return NotImplemented

    differences: list[tuple[str, Difference]] = []
    for name, key in comparable:
        first, second = getattr(one, name), getattr(two, name)
        if key is not None:
            first, second = key(first), key(second)
        difference = differ(first, second)
        if difference is not None:
            differences.append((f".{name}", difference))

    if not differences:
        return None
    return Nested(differences=differences)


def _matching_key(
    differ: Differ,
    key: Any,
    other_keys: dict[Any, Any],
) -> Any:
    """
    Return the key in `other_keys` that matches `key` under `differ`.
    """
    other = other_keys.get(key, _MISSING)
    if other is not _MISSING and differ(key, other) is None:
        return other
    return _MISSING


def _strict_set_difference(
    differ: Differ,
    one: Set[Any],
    two: Set[Any],
) -> set[Any]:
    """
    Elements of `one` with no match in `two` under `differ`.
    """
    by_eq = {each: each for each in two}
    return {
        each
        for each in one
        if each not in by_eq or differ(each, by_eq[each]) is not None
    }


def _sequences_comparable(one: Sequence[Any], two: Sequence[Any]) -> bool:
    """
    Whether Python's equality protocol even compares these two sequences.
    """
    one_type, two_type = type(one), type(two)
    if (
        isinstance(one, two_type)
        or isinstance(two, one_type)
        or one_type.__eq__ is two_type.__eq__
    ):
        return True
    try:
        return (
            one_type.__eq__(one, two) is not NotImplemented
            or two_type.__eq__(two, one) is not NotImplemented
        )
    except RecursionError:
        return True


def _namedtuple_fields(
    one: Sequence[Any],
    two: Sequence[Any],
) -> tuple[str, ...] | None:
    """
    Field names if both objects are instances of the same `NamedTuple`.
    """
    klass = type(one)
    if (
        klass is not type(two)
        or not isinstance(one, tuple)
        or klass.__eq__ is not tuple.__eq__
    ):
        return None
    names = getattr(klass, "_fields", None)
    if (
        isinstance(names, tuple)
        and len(names) == len(one) == len(two)
        and all(isinstance(name, str) for name in names)
    ):
        return names
    return None


def _comparable_fields(
    klass: type,
) -> tuple[tuple[str, Callable[[Any], Any] | None], ...] | None:
    """
    Fields taking part in equality, for classes with generated `__eq__`.

    Returns:

        pairs of each field's name and optional comparison key, or
        `None` for classes without generated field equality

    """
    owner = next(each for each in klass.__mro__ if "__eq__" in each.__dict__)
    eq = owner.__dict__["__eq__"]
    if not isinstance(eq, FunctionType):
        return None
    filename = eq.__code__.co_filename
    if is_attrs_class(owner) and filename.startswith("<attrs generated "):
        return tuple(
            (each.name, each.eq_key) for each in attrs_fields(owner) if each.eq
        )
    params = owner.__dict__.get("__dataclass_params__")
    if (
        is_dataclass(owner)
        and params is not None
        and params.eq
        and filename == "<string>"
    ):
        return tuple(
            (each.name, None)
            for each in dataclass_fields(owner)
            if each.compare
        )
    return None


#: Diffing for particular types, checked against the type's own MRO.
BUILTIN_REGISTRY: Mapping[type, Implementation] = MappingProxyType(
    {
        Counter: counters,
        OrderedDict: ordered_dicts,
        range: ranges,
        str: strings,
    },
)

#: Diffing for whole categories of object, tried in order afterwards.
#: Each declines by returning `NotImplemented`, so order only matters
#: where a type could plausibly match more than one of them.
BUILTIN_FALLBACKS: tuple[Implementation, ...] = (
    mappings,
    sets,
    sequences,
    fields,
)
