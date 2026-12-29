from collections import Counter, OrderedDict, UserList, deque
from collections.abc import Sequence
from dataclasses import dataclass, field as dataclass_field
from textwrap import dedent
from typing import NamedTuple

from attrs import define, field, frozen
import pytest

from diff import (
    Constant,
    Diffable,
    Differ,
    Difference,
    DifferentOrder,
    DifferentTypes,
    Nested,
    OnlyInOne,
    OnlyInTwo,
    Text,
    Uncommon,
    Unequal,
    diff,
    eq_from_diff,
)


class TestProtocol:
    def test_custom_diff(self):
        class Something:
            def __diff__(self, other):
                return Constant(explanation="nope")

        assert diff(Something(), 12).explain() == "nope"

    def test_diff_returning_none_means_equal(self):
        class AlwaysTheSame:
            def __diff__(self, other):
                return None

        assert diff(AlwaysTheSame(), 12) is None

    def test_not_implemented_falls_back(self):
        class NoIdea:
            def __diff__(self, other):
                return NotImplemented

        one, two = NoIdea(), NoIdea()
        assert diff(one, two) == Unequal(one=one, two=two)

    def test_not_implemented_lets_the_other_side_try(self):
        class NoIdea:
            def __diff__(self, other):
                return NotImplemented

        class SomeIdea:
            def __diff__(self, other):
                return Constant(explanation="I got this")

        assert diff(NoIdea(), SomeIdea()).explain() == "I got this"

    def test_the_second_object_gets_a_turn(self):
        class Rightmost:
            def __diff__(self, other):
                return Constant(explanation="the right one spoke")

        difference = diff(12, Rightmost())
        assert difference.explain() == "the right one spoke"

    def test_the_second_objects_difference_is_reversed(self):
        class Rightmost:
            def __diff__(self, other):
                return OnlyInOne(value=37)

        # 37 was only in `Rightmost`, which was the *second* object.
        assert diff(12, Rightmost()) == OnlyInTwo(value=37)

    def test_a_foreign_difference_is_reversed_too(self):
        """
        Reversal goes through the protocol, not through our own types.
        """

        @frozen
        class Sided:
            side: str

            def explain(self):
                return f"seen from the {self.side}"

            def reversed(self):
                other = "left" if self.side == "right" else "right"
                return Sided(side=other)

        class Rightmost:
            def __diff__(self, other):
                return Sided(side="left")

        difference = diff(12, Rightmost())
        assert difference == Sided(side="right")
        assert difference.explain() == "seen from the right"

    def test_the_first_object_wins(self):
        class Leftmost:
            def __diff__(self, other):
                return Constant(explanation="the left one spoke")

        class Rightmost:
            def __diff__(self, other):  # pragma: no cover
                return Constant(explanation="the right one spoke")

        difference = diff(Leftmost(), Rightmost())
        assert difference.explain() == "the left one spoke"

    def test_a_subclass_goes_first(self):
        class Parent:
            def __diff__(self, other):  # pragma: no cover
                return Constant(explanation="parent")

        class Child(Parent):
            def __diff__(self, other):
                return Constant(explanation="child")

        assert diff(Parent(), Child()).explain() == "child"

    def test_a_subclass_which_does_not_override_does_not_go_first(self):
        class Parent:
            def __diff__(self, other):
                return OnlyInOne(value=12)

        class Child(Parent):
            pass

        assert diff(Parent(), Child()) == OnlyInOne(value=12)

    def test_diff_is_looked_up_on_the_type(self):
        """
        Special methods live on types, not on instances.
        """

        class Sneaky:
            pass

        one = Sneaky()
        one.__diff__ = lambda other: Constant(explanation="from the instance")
        assert diff(one, Sneaky()) != Constant(explanation="from the instance")

    def test_classes_are_not_diffable_just_by_having_the_attribute(self):
        """
        A class has a `__diff__` attribute, but is not itself diffable.
        """

        class One:
            def __diff__(self, other):
                return Constant(explanation="nope")  # pragma: no cover

        class Two:
            def __diff__(self, other):
                return Constant(explanation="nope")  # pragma: no cover

        assert diff(One, Two) == Unequal(one=One, two=Two)

    def test_custom_diff_inherits_active_differ(self):
        class Box:
            def __init__(self, value):
                self.value = value

            def __diff__(self, other):
                if not isinstance(other, Box):
                    return NotImplemented  # pragma: no cover
                return diff(self.value, other.value)

        assert diff(Box(1), Box(True)) is None
        assert Differ(strict_types=True)(Box(1), Box(True)) == DifferentTypes(
            one=1,
            two=True,
        )

        class Widget:
            pass

        def widgets(differ, one, two):
            return Constant(explanation="custom widget")

        custom = diff.with_implementation(Widget, widgets)
        explanation = custom(Box(Widget()), Box(Widget())).explain()
        assert explanation == "custom widget"

    def test_explicit_differ_inside_diff_is_not_overridden(self):
        relaxed = Differ(strict_types=False)

        class RelaxedBox:
            def __init__(self, value):
                self.value = value

            def __diff__(self, other):
                if not isinstance(other, RelaxedBox):
                    return NotImplemented  # pragma: no cover
                return relaxed(self.value, other.value)

        strict = Differ(strict_types=True)
        assert strict(RelaxedBox(1), RelaxedBox(True)) is None

    def test_delegating_to_another_differ_does_not_hit_cycle_guard(self):
        class Box:
            def __init__(self, value):
                self.value = value

        inner = Differ()

        def wrapper(differ, one, two):
            return inner(one, two)

        outer = diff.with_implementation(Box, wrapper)
        one, two = Box(1), Box(2)
        assert outer(one, two) == Unequal(one=one, two=two)


class TestDiff:
    def test_equal_returns_none(self):
        assert diff(12, 12) is None

    def test_identical_objects_never_differ(self):
        one = object()
        assert diff(one, one) is None

    def test_nan_does_not_differ_from_itself(self):
        nan = float("nan")
        assert diff(nan, nan) is None

    def test_distinct_nans_do_differ(self):
        assert diff(float("nan"), float("nan")) is not None

    def test_no_specific_diff_info(self):
        one, two = object(), object()
        assert diff(one, two) == Unequal(one=one, two=two)

    def test_nonequality_is_truthy(self):
        one, two = object(), object()
        assert diff(one, two)


class TestCycles:
    """
    Objects which contain themselves shouldn't blow the stack.

    Plain ``==`` does, so here we manage slightly better than Python.
    """

    def test_plain_equality_cannot_do_this(self):
        one, two = [], []
        one.append(one)
        two.append(two)
        with pytest.raises(RecursionError):
            one == two  # noqa: B015

    def test_two_equal_cycles(self):
        one, two = [], []
        one.append(one)
        two.append(two)
        assert diff(one, two) is None

    def test_two_differing_cycles(self):
        one, two = [1], [2]
        one.append(one)
        two.append(two)
        assert diff(one, two).explain() == "[0]: 1 != 2"

    def test_a_cycle_against_a_finite_object(self):
        one = [1]
        one.append(one)
        assert diff(one, [1, [1, [1]]]) is not None

    def test_mutually_recursive_mappings(self):
        one, two = {}, {}
        one["self"], two["self"] = one, two
        assert diff(one, two) is None

    def test_a_cycle_under_a_differing_key(self):
        cycle = {}
        cycle["self"] = cycle
        one = {"a": 1, "cycle": cycle}
        two = {"a": 2, "cycle": cycle}
        assert diff(one, two).explain() == "['a']: 1 != 2"

    def test_the_guard_is_unwound(self):
        """
        Diffing the same pair again still works the second time round.
        """
        one, two = {"a": 1}, {"a": 2}
        first = diff(one, two)
        assert first is not None
        assert diff(one, two) == first


class TestStrictTypes:
    def test_by_default_true_is_one(self):
        assert diff(1, True) is None

    def test_strictly_true_is_not_one(self):
        strict = Differ(strict_types=True)
        assert strict(1, True) == DifferentTypes(one=1, two=True)

    def test_strictly_equal_things_of_one_type_are_still_equal(self):
        strict = Differ(strict_types=True)
        assert strict(1, 1) is None

    def test_strict_types_skips_diff(self):
        class Anything:
            def __diff__(self, other):
                return Constant(explanation="nope")  # pragma: no cover

        strict = Differ(strict_types=True)
        assert isinstance(strict(Anything(), 12), DifferentTypes)


class TestRegistry:
    def test_with_implementation(self):
        class Widget:
            def __init__(self, size):
                self.size = size

        def widgets(differ, one, two):
            return Constant(explanation=f"{one.size} vs {two.size}")

        differ = diff.with_implementation(Widget, widgets)
        assert differ(Widget(1), Widget(2)).explain() == "1 vs 2"

    def test_implementations_are_inherited_along_the_mro(self):
        class Widget:
            pass

        class Gadget(Widget):
            pass

        def widgets(differ, one, two):
            return Constant(explanation="a widget of some sort")

        differ = diff.with_implementation(Widget, widgets)
        explanation = differ(Gadget(), Gadget()).explain()
        assert explanation == "a widget of some sort"

    def test_the_type_itself_still_wins(self):
        class Widget:
            def __diff__(self, other):
                return Constant(explanation="the widget spoke")

        def widgets(differ, one, two):
            return Constant(explanation="nope")  # pragma: no cover

        differ = diff.with_implementation(Widget, widgets)
        assert differ(Widget(), Widget()).explain() == "the widget spoke"

    def test_the_second_objects_type_is_looked_up_too(self):
        class Widget:
            pass

        def widgets(differ, one, two):
            # registered implementations are only handed their own type
            assert isinstance(one, Widget)
            return OnlyInOne(value="a widget")

        differ = diff.with_implementation(Widget, widgets)
        # the widget was the *second* argument, so this is turned around
        assert differ(12, Widget()) == OnlyInTwo(value="a widget")

    def test_a_more_derived_registration_wins(self):
        class Widget:
            pass

        class Gadget(Widget):
            pass

        def widgets(differ, one, two):
            return Constant(explanation="widget")  # pragma: no cover

        def gadgets(differ, one, two):
            return Constant(explanation="gadget")

        differ = diff.with_implementation(
            Widget,
            widgets,
        ).with_implementation(Gadget, gadgets)
        assert differ(Gadget(), Gadget()).explain() == "gadget"

    def test_a_registered_subclass_goes_before_its_parent(self):
        class Widget:
            pass

        class Gadget(Widget):
            pass

        def widgets(differ, one, two):  # pragma: no cover
            return OnlyInOne(value="widget")

        def gadgets(differ, one, two):
            return OnlyInOne(value="gadget")

        differ = diff.with_implementation(
            Widget,
            widgets,
        ).with_implementation(Gadget, gadgets)
        assert differ(Widget(), Gadget()) == OnlyInTwo(value="gadget")

    def test_an_inherited_registration_does_not_reverse_order(self):
        class Widget:
            pass

        class Gadget(Widget):
            pass

        def widgets(differ, one, two):
            return OnlyInOne(value=one)

        differ = diff.with_implementation(Widget, widgets)
        parent, child = Widget(), Gadget()
        assert differ(parent, child) == OnlyInOne(value=parent)

    def test_a_fallback_is_tried_once_per_pair(self):
        calls = 0

        def count(differ, one, two):
            nonlocal calls
            calls += 1
            return NotImplemented

        differ = diff.with_fallback(count)
        assert differ(1, 2) == Unequal(one=1, two=2)
        assert calls == 1

    def test_the_registry_is_not_mutated_in_place(self):
        class Widget:
            pass

        def widgets(differ, one, two):
            return Constant(explanation="nope")  # pragma: no cover

        one = diff.with_implementation(Widget, widgets)
        with pytest.raises(TypeError):
            one._registry[int] = widgets

    def test_with_fallback(self):
        class Widget:
            pass

        def anything(differ, one, two):
            return Constant(explanation="caught by the fallback")

        differ = diff.with_fallback(anything)
        explanation = differ(Widget(), Widget()).explain()
        assert explanation == "caught by the fallback"

    def test_a_declining_fallback_is_skipped(self):
        def never(differ, one, two):
            return NotImplemented

        differ = diff.with_fallback(never)
        assert differ(1, 2) == Unequal(one=1, two=2)

    def test_an_implementation_can_recurse(self):
        class Widget:
            def __init__(self, size):
                self.size = size

        def widgets(differ, one, two):
            return differ(one.size, two.size)

        differ = diff.with_implementation(Widget, widgets)
        assert differ(Widget(1), Widget(1)) is None
        assert differ(Widget(1), Widget(2)) == Unequal(one=1, two=2)

    def test_with_implementation_leaves_the_original_alone(self):
        class Widget:
            pass

        def widgets(differ, one, two):
            return Constant(explanation="nope")  # pragma: no cover

        diff.with_implementation(Widget, widgets)
        assert isinstance(diff(Widget(), Widget()), Unequal)

    def test_with_fallback_leaves_the_original_alone(self):
        def anything(differ, one, two):
            return Constant(explanation="nope")  # pragma: no cover

        diff.with_fallback(anything)
        assert diff(object(), object()) is not None

    def test_configuration_is_preserved(self):
        def widgets(differ, one, two):
            return Constant(explanation="the implementation ran")

        def anything(differ, one, two):
            return Constant(explanation="the fallback ran")

        differ = (
            Differ(strict_types=True)
            .with_fallback(anything)
            .with_implementation(complex, widgets)
        )
        assert differ(1, True) == DifferentTypes(one=1, two=True)
        assert differ(1, 2).explain() == "the fallback ran"
        assert differ(1j, 2j).explain() == "the implementation ran"


class TestEqFromDiff:
    def test_equal(self):
        assert Version(1) == Version(1)

    def test_unequal(self):
        assert Version(1) != Version(2)

    def test_not_implemented_passes_through(self):
        assert Version(1) != "not a version"
        assert Version(1).__eq__("not a version") is NotImplemented

    def test_it_is_unhashable_like_any_class_defining_eq(self):
        with pytest.raises(TypeError):
            hash(Version(1))

    def test_an_explicit_hash_survives(self):
        sentinel = 37

        @eq_from_diff
        class Hashable:
            def __diff__(self, other):
                return None  # pragma: no cover

            def __hash__(self):
                return sentinel

        assert hash(Hashable()) == sentinel

    def test_it_needs_a_diff(self):
        with pytest.raises(TypeError):

            @eq_from_diff
            class Nope:
                pass

    def test_it_will_not_clobber_an_eq(self):
        with pytest.raises(TypeError):

            @eq_from_diff
            class Nope:  # noqa: PLW1641
                def __diff__(self, other):
                    return None  # pragma: no cover

                def __eq__(self, other):
                    return True  # pragma: no cover

    def test_an_inherited_diff_is_enough(self):
        class Parent:
            def __diff__(self, other):
                return None

        @eq_from_diff
        class Child(Parent):
            pass

        assert Child() == Child()

    def test_the_class_is_returned(self):
        assert Version(1).number == 1

    def test_eq_does_not_inherit_active_differ(self):
        @eq_from_diff
        class Wrapper:
            def __init__(self, value):
                self.value = value

            def __diff__(self, other):
                if not isinstance(other, Wrapper):
                    return NotImplemented  # pragma: no cover
                return diff(self.value, other.value)

        class ChecksEq:
            def __diff__(self, other):
                return None if Wrapper(1) == Wrapper(True) else Constant("no")

        assert Differ(strict_types=True)(ChecksEq(), ChecksEq()) is None


@eq_from_diff
class Version:
    """
    A class which knows only how it differs, and gets `__eq__` for free.
    """

    def __init__(self, number):
        self.number = number

    def __diff__(self, other):
        if not isinstance(other, Version):
            return NotImplemented
        if self.number == other.number:
            return None
        return Constant(explanation=f"v{self.number} vs v{other.number}")


class TestStrings:
    def test_indented_block(self):
        one = "if ready:\n  first()\n  if ok:\n    second()\ndone()"
        two = "if ready:\n    first()\n    if ok:\n      second()\ndone()"

        difference = diff(one, two)
        assert difference.explain() == (
            "lines 2-4 have 2 extra leading spaces in the second string"
        )
        assert difference.reversed().explain() == (
            "lines 2-4 have 2 extra leading spaces in the first string"
        )

    def test_indented_block_with_tabs(self):
        difference = diff("a\r\nb\r\n", "\ta\r\n\tb\r\n")
        assert difference.explain() == (
            "lines 1-2 have 1 extra leading tab in the second string"
        )

    @pytest.mark.parametrize(
        "two",
        [
            " a\nb\nc",  # Only one line changed.
            " a\nb\n c",  # Separate changes.
            " a\n  b\nc",  # Uneven indentation.
            " a\n B\nc",  # Changed content.
            " a\n b\nc\n",  # A new trailing newline.
            " a\n b",  # A deleted line.
        ],
    )
    def test_other_changes_still_show_the_line_diff(self, two):
        lines = diff("a\nb\nc", two).explain().splitlines()
        assert "- a" in lines
        assert "+  a" in lines

    def test_multiline(self):
        one = "foo\nbar\nbaz"
        two = "foo\nquux\nbaz"
        assert diff(one, two).explain() == dedent(
            """
              foo
            - bar
            + quux
              baz
            """,
        ).strip("\n")

    def test_one_line(self):
        assert diff("foo", "bar") == Unequal(one="foo", two="bar")

    def test_a_common_prefix_is_pointed_at(self):
        difference = diff("foobar", "foobaz")
        assert difference == Text(one="foobar", two="foobaz")
        assert difference.explain() == (
            "'foobar' != 'foobaz' (differing at index 5)"
        )

    def test_a_string_prefix_of_another(self):
        explanation = diff("foo", "foobar").explain()
        assert explanation == "'foo' != 'foobar' (differing at index 3)"

    def test_multiline_is_reversible(self):
        one = "foo\nbar\nbaz"
        two = "foo\nquux\nbaz"
        assert diff(one, two).reversed() == diff(two, one)
        assert diff(one, two).reversed().explain() == dedent(
            """
              foo
            - quux
            + bar
              baz
            """,
        ).strip("\n")

    def test_single_line_trailing_newline(self):
        explanation = diff("foo\n", "foo").explain()
        assert explanation == "'foo\\n' != 'foo' (differing at index 3)"

    def test_multiline_trailing_newline(self):
        assert diff("a\nb\n", "a\nb").explain() == dedent(
            """
              'a\\n'
            - 'b\\n'
            ?   --
            + 'b'
            """,
        ).strip("\n")

    def test_multiline_line_endings(self):
        explanation = diff("a\r\nb", "a\nb").explain()
        assert "- 'a\\r\\n'" in explanation
        assert "+ 'a\\n'" in explanation

    def test_str_subclass_with_custom_eq_and_same_text(self):
        class WeirdStr(str):  # noqa: PLW1641
            __slots__ = ()

            def __eq__(self, other):
                return self is other

        one, two = WeirdStr("foo"), WeirdStr("foo")
        assert diff(one, two) == Unequal(one=one, two=two)

    def test_equal(self):
        # a distinct object, so we don't just short-circuit on identity
        assert diff("foo", "FOO".lower()) is None

    def test_a_string_is_not_a_sequence_of_characters(self):
        assert diff("ab", "xy") == Unequal(one="ab", two="xy")

    def test_against_a_non_string(self):
        assert diff("ab", 12) == Unequal(one="ab", two=12)

    def test_bytes_are_left_whole(self):
        assert diff(b"ab", b"ax") == Unequal(one=b"ab", two=b"ax")

    def test_memoryview_is_left_whole(self):
        one, two = memoryview(b"ab"), memoryview(b"ax")
        assert diff(one, two) == Unequal(one=one, two=two)
        assert diff(memoryview(b"ab"), b"ab") is None


class TestMappings:
    def test_a_differing_value(self):
        difference = diff({"a": 1, "b": 2}, {"a": 1, "b": 3})
        assert difference.explain() == "['b']: 2 != 3"

    def test_a_missing_key(self):
        difference = diff({"a": 1, "b": 2}, {"a": 1})
        assert difference.explain() == "['b']: 2 is only in the first object"

    def test_an_extra_key(self):
        difference = diff({"a": 1}, {"a": 1, "b": 2})
        assert difference.explain() == "['b']: 2 is only in the second object"

    def test_nesting_is_flattened_into_a_path(self):
        difference = diff({"a": {"b": {"c": 1}}}, {"a": {"b": {"c": 2}}})
        assert difference.explain() == "['a']['b']['c']: 1 != 2"

    def test_equal(self):
        assert diff({"a": 1}, {"a": 1}) is None

    def test_against_a_non_mapping(self):
        assert diff({"a": 1}, 12) == Unequal(one={"a": 1}, two=12)

    def test_differing_mapping_types(self):
        assert diff({"a": 1}, OrderedDict(a=1)) is None

    def test_strict_types_distinguishes_keys(self):
        strict = Differ(strict_types=True)
        difference = strict({1: "a"}, {True: "a"})
        assert difference == Nested(
            differences=[
                ("[1]", OnlyInOne(value="a")),
                ("[True]", OnlyInTwo(value="a")),
            ],
        )
        assert strict({1: "a"}, {1: "b"}).explain() == "[1]: 'a' != 'b'"
        assert strict({1: "a"}, {1: "a"}) is None


class TestOrderedDict:
    def test_equal_same_order(self):
        one = OrderedDict([("a", 1), ("b", 2)])
        two = OrderedDict([("a", 1), ("b", 2)])
        assert diff(one, two) is None

    def test_different_order(self):
        one = OrderedDict([("a", 1), ("b", 2)])
        two = OrderedDict([("b", 2), ("a", 1)])
        difference = diff(one, two)
        assert difference == DifferentOrder(one=("a", "b"), two=("b", "a"))
        assert difference.explain() == (
            "different order: ['a', 'b'] != ['b', 'a']"
        )

    def test_differing_values_reported_before_order(self):
        one = OrderedDict([("a", 1), ("b", 2)])
        two = OrderedDict([("b", 3), ("a", 1)])
        assert diff(one, two).explain() == "['b']: 2 != 3"

    def test_against_plain_dict_ignores_order(self):
        one = OrderedDict([("a", 1), ("b", 2)])
        assert diff(one, {"b": 2, "a": 1}) is None

    def test_against_non_mapping(self):
        one = OrderedDict([("a", 1)])
        assert diff(one, 12) == Unequal(one=one, two=12)


class TestCounter:
    def test_missing_keys_equal_zero(self):
        assert diff(Counter(a=0), Counter()) is None
        assert diff(Counter(), Counter(a=0)) is None

    def test_differing_counts(self):
        assert diff(Counter(a=2), Counter(a=1)).explain() == "['a']: 2 != 1"

    def test_missing_nonzero_key(self):
        assert diff(Counter(a=2), Counter()).explain() == "['a']: 2 != 0"
        assert diff(Counter(), Counter(a=2)).explain() == "['a']: 0 != 2"

    def test_against_plain_dict_does_not_ignore_zeros(self):
        difference = diff(Counter(a=0), {})
        assert difference.explain() == "['a']: 0 is only in the first object"

    def test_strict_types_distinguishes_keys(self):
        strict = Differ(strict_types=True)
        assert strict(Counter({1: 1}), Counter({True: 1})) == Nested(
            differences=[
                ("[1]", Unequal(one=1, two=0)),
                ("[True]", Unequal(one=0, two=1)),
            ],
        )
        assert strict(Counter({1: 1}), Counter({1: 2})).explain() == (
            "[1]: 1 != 2"
        )
        assert strict(Counter({1: 1}), Counter({1: 1})) is None
        assert strict(Counter({1: 0}), Counter({True: 0})) is None
        assert strict(Counter({1: 1}), Counter({1: 1, 2: 0})) is None


class TestSequences:
    def test_a_differing_element(self):
        assert diff([1, 2, 3], [1, 9, 3]).explain() == "[1]: 2 != 9"

    def test_a_shorter_second(self):
        difference = diff([1, 2], [1])
        assert difference.explain() == "[1]: 2 is only in the first object"

    def test_a_longer_second(self):
        difference = diff([1], [1, 2])
        assert difference.explain() == "[1]: 2 is only in the second object"

    def test_equal(self):
        assert diff([1, 2], [1, 2]) is None

    def test_tuples(self):
        assert diff((1, 2), (1, 9)).explain() == "[1]: 2 != 9"

    def test_a_list_is_not_a_tuple(self):
        """
        Equal elements wouldn't make these equal, so say the real reason.
        """
        assert diff([1, 2], (1, 2)) == DifferentTypes(one=[1, 2], two=(1, 2))
        assert diff([1, 2], (1, 9)) == DifferentTypes(one=[1, 2], two=(1, 9))

    def test_a_range_is_not_a_list(self):
        assert diff(range(2), [0, 1]) == DifferentTypes(
            one=range(2),
            two=[0, 1],
        )

    def test_ranges_do_not_materialize(self):
        one, two = range(10**9), range(10**9 + 1)
        assert diff(one, two) == Unequal(one=one, two=two)
        assert diff(range(0, 0, 1), range(5, 2, 1)) is None
        assert diff(range(0, 3, 2), range(0, 4, 2)) is None

    def test_a_subclass_is_still_a_list(self):
        class MyList(list):
            pass

        assert diff(MyList([1, 2]), [1, 2]) is None
        assert diff(MyList([1, 2]), [1, 9]).explain() == "[1]: 2 != 9"

    def test_sibling_list_subclasses_are_comparable(self):
        class LeftList(list):
            pass

        class RightList(list):
            pass

        assert diff(LeftList([1, 2]), RightList([1, 2])) is None
        assert diff(LeftList([1, 2]), RightList([1, 9])).explain() == (
            "[1]: 2 != 9"
        )

    def test_deques(self):
        assert diff(deque([1, 2]), deque([1, 9])).explain() == "[1]: 2 != 9"
        assert diff(deque([1]), [1]) == DifferentTypes(one=deque([1]), two=[1])

    def test_user_list_against_list(self):
        assert diff(UserList([1, 2]), [1, 2]) is None
        assert diff(UserList([1, 2]), [1, 9]).explain() == "[1]: 2 != 9"
        assert diff([1, 2], UserList([1, 9])).explain() == "[1]: 2 != 9"

    def test_cyclic_user_list_against_cyclic_list(self):
        one = UserList()
        one.append(one)
        two: list = []
        two.append(two)
        assert diff(one, two) is None

    def test_named_tuples_use_field_names(self):
        class Coords(NamedTuple):
            x: int
            y: int

        assert diff(Coords(1, 2), Coords(1, 2)) is None
        assert diff(Coords(1, 2), Coords(1, 9)).explain() == ".y: 2 != 9"

    def test_different_named_tuple_types_still_compare_as_tuples(self):
        class Left(NamedTuple):
            x: int
            y: int

        class Right(NamedTuple):
            x: int
            y: int

        assert diff(Left(1, 2), Right(1, 2)) is None
        assert diff(Left(1, 2), Right(1, 9)).explain() == "[1]: 2 != 9"
        assert diff(Left(1, 2), (1, 9)).explain() == "[1]: 2 != 9"

    def test_named_tuple_with_custom_eq_falls_back_to_indices(self):
        class CustomNT(NamedTuple):  # noqa: PLW1641
            x: int
            y: int

            def __eq__(self, other):
                return tuple.__eq__(self, other)

        one, two = CustomNT(1, 2), CustomNT(1, 9)
        assert (one == two) is False
        assert diff(one, two).explain() == "[1]: 2 != 9"

    def test_sequence_without_eq_is_left_alone(self):
        class BareSequence(Sequence):
            def __init__(self, items):
                self._items = items

            def __getitem__(self, index):
                return self._items[index]  # pragma: no cover

            def __len__(self):
                return len(self._items)  # pragma: no cover

        one, two = BareSequence([1]), BareSequence([1])
        assert one != two
        assert diff(one, two) == Unequal(one=one, two=two)

    def test_against_a_non_sequence(self):
        assert diff([1], 12) == Unequal(one=[1], two=12)

    def test_against_a_string(self):
        assert diff(["a", "b"], "ab") == Unequal(one=["a", "b"], two="ab")


class TestSets:
    def test_both_directions(self):
        difference = diff({1, 2, 3}, {2, 3, 4})
        assert difference.explain() == dedent(
            """
            only in the first object: 1
            only in the second object: 4
            """,
        ).strip("\n")

    def test_only_in_the_first(self):
        difference = diff({1, 2}, {1})
        assert difference.explain() == "only in the first object: 2"

    def test_only_in_the_second(self):
        difference = diff({1}, {1, 2})
        assert difference.explain() == "only in the second object: 2"

    def test_ordering_does_not_depend_on_hashing(self):
        difference = diff({"b", "a", "c"}, set())
        assert difference.explain() == (
            "only in the first object: 'a', 'b', 'c'"
        )

    def test_equal(self):
        assert diff({1}, {1}) is None

    def test_frozensets(self):
        assert diff(frozenset([1]), {1}) is None

    def test_against_a_non_set(self):
        assert diff({1}, 12) == Unequal(one={1}, two=12)

    def test_dict_items_with_unhashable_values_do_not_crash(self):
        one, two = {"a": [1]}.items(), {"a": [2]}.items()
        assert diff(one, two) == Unequal(one=one, two=two)
        assert diff({"a": [1]}.items(), {"a": [1]}.items()) is None
        assert diff({"a": 1}.items(), {"a": 2}.items()) == Uncommon(
            one={("a", 1)},
            two={("a", 2)},
        )

    def test_strict_types_distinguishes_elements(self):
        strict = Differ(strict_types=True)
        assert strict({1, 2}, {True, 2}) == Uncommon(one={1}, two={True})
        assert strict({1, 2}, {1, 2}) is None
        one, two = {"a": [1]}.items(), {"a": [2]}.items()
        assert strict(one, two) == Unequal(one=one, two=two)


@define
class Config:
    timeout: int
    retries: int


@define
class Secretive:
    shown: int
    hidden: int = field(eq=False)


@define
class CaseInsensitive:
    name: str = field(eq=str.lower)


@define(eq=False)
class IdentityAttrs:
    value: int


@define
class CustomEqAttrs:  # noqa: PLW1641
    value: int

    def __eq__(self, other):
        return isinstance(other, CustomEqAttrs)


@dataclass
class Point:
    x: int
    y: int


@dataclass
class Vector:
    x: int
    y: int


@dataclass(eq=False)
class IdentityDataclass:
    value: int


@dataclass
class CustomEqDataclass:  # noqa: PLW1641
    value: int

    def __eq__(self, other):
        return isinstance(other, CustomEqDataclass)


@dataclass(eq=False)
class PointWithExtra(Point):
    extra: int = 0


@dataclass
class Tagged:
    value: int
    tag: str = dataclass_field(compare=False)


class TestFields:
    def test_attrs(self):
        difference = diff(Config(30, 3), Config(60, 3))
        assert difference.explain() == ".timeout: 30 != 60"

    def test_dataclasses(self):
        assert diff(Point(1, 2), Point(1, 3)).explain() == ".y: 2 != 3"

    def test_equal(self):
        assert diff(Point(1, 2), Point(1, 2)) is None

    def test_fields_excluded_from_equality_are_ignored(self):
        assert diff(Secretive(1, 2), Secretive(1, 3)) is None

    def test_dataclass_fields_excluded_from_comparison_are_ignored(self):
        assert diff(Tagged(1, "a"), Tagged(1, "b")) is None

    def test_attrs_eq_key_is_respected(self):
        assert diff(CaseInsensitive("Foo"), CaseInsensitive("foo")) is None
        explanation = diff(
            CaseInsensitive("Foo"),
            CaseInsensitive("Bar"),
        ).explain()
        assert explanation == ".name: 'foo' != 'bar'"

    def test_unrelated_dataclasses_with_same_fields_are_unequal(self):
        one, two = Point(1, 2), Vector(1, 2)
        assert one != two
        assert diff(one, two) == Unequal(one=one, two=two)

    def test_eq_false_classes_are_left_alone(self):
        one, two = IdentityDataclass(1), IdentityDataclass(1)
        assert diff(one, two) == Unequal(one=one, two=two)

        a, b = IdentityAttrs(1), IdentityAttrs(1)
        assert diff(a, b) == Unequal(one=a, two=b)

    def test_custom_eq_classes_are_left_alone(self):
        assert diff(CustomEqDataclass(1), CustomEqDataclass(2)) is None
        assert diff(CustomEqAttrs(1), CustomEqAttrs(2)) is None

    def test_inherited_generated_eq_only_compares_owners_fields(self):
        assert diff(PointWithExtra(1, 2, 10), PointWithExtra(1, 2, 20)) is None
        assert (
            diff(
                PointWithExtra(1, 2, 10),
                PointWithExtra(1, 9, 10),
            ).explain()
            == ".y: 2 != 9"
        )
        one, two = PointWithExtra(1, 2, 10), Point(1, 2)
        assert diff(one, two) == Unequal(one=one, two=two)

    def test_differing_classes_are_left_alone(self):
        one, two = Config(30, 3), Point(1, 2)
        assert diff(one, two) == Unequal(one=one, two=two)

    def test_a_plain_object_is_left_alone(self):
        one, two = object(), object()
        assert diff(one, two) == Unequal(one=one, two=two)

    def test_recursing_into_containers(self):
        one = {"points": [Point(1, 2)]}
        two = {"points": [Point(1, 9)]}
        assert diff(one, two).explain() == "['points'][0].y: 2 != 9"


class TestConstant:
    def test_it_has_a_constant_explanation(self):
        difference = Constant(explanation="my explanation")
        assert difference.explain() == "my explanation"

    def test_it_is_a_difference(self):
        assert isinstance(Constant(explanation="foo"), Difference)

    def test_reversing_does_nothing(self):
        difference = Constant(explanation="my explanation")
        assert difference.reversed() is difference


class TestUnequal:
    def test_explain(self):
        assert Unequal(one=1, two=2).explain() == "1 != 2"

    def test_reversed(self):
        assert Unequal(one=1, two=2).reversed() == Unequal(one=2, two=1)


class TestDifferentTypes:
    def test_explain(self):
        difference = DifferentTypes(one=1, two="1")
        assert difference.explain() == "1 is a int but '1' is a str"

    def test_reversed(self):
        difference = DifferentTypes(one=1, two="1")
        assert difference.reversed() == DifferentTypes(one="1", two=1)


class TestDifferentOrder:
    def test_explain(self):
        difference = DifferentOrder(one=("a", "b"), two=("b", "a"))
        assert difference.explain() == (
            "different order: ['a', 'b'] != ['b', 'a']"
        )

    def test_reversed(self):
        difference = DifferentOrder(one=("a", "b"), two=("b", "a"))
        assert difference.reversed() == DifferentOrder(
            one=("b", "a"),
            two=("a", "b"),
        )


class TestText:
    def test_explain_without_common_prefix(self):
        assert Text(one="foo", two="bar").explain() == "'foo' != 'bar'"

    def test_reversed(self):
        assert Text(one="foobar", two="foobaz").reversed() == Text(
            one="foobaz",
            two="foobar",
        )


class TestOnlyIn:
    def test_one_explain(self):
        explanation = OnlyInOne(value=12).explain()
        assert explanation == "12 is only in the first object"

    def test_two_explain(self):
        explanation = OnlyInTwo(value=12).explain()
        assert explanation == "12 is only in the second object"

    def test_one_reversed(self):
        assert OnlyInOne(value=12).reversed() == OnlyInTwo(value=12)

    def test_two_reversed(self):
        assert OnlyInTwo(value=12).reversed() == OnlyInOne(value=12)


class TestUncommon:
    def test_reversed(self):
        difference = Uncommon(one={1}, two={2})
        assert difference.reversed() == Uncommon(one={2}, two={1})

    def test_empty_is_rejected(self):
        with pytest.raises(ValueError, match="at least one"):
            Uncommon(one=(), two=())


class TestNested:
    def test_empty_is_rejected(self):
        with pytest.raises(ValueError, match="at least one"):
            Nested(differences=())

    def test_iteration(self):
        inner = Unequal(one=1, two=2)
        nested = Nested(differences=[("['a']", inner)])
        assert list(nested) == [("['a']", inner)]

    def test_flattened(self):
        inner = Unequal(one=1, two=2)
        nested = Nested(
            differences=[
                ("['a']", Nested(differences=[("['b']", inner)])),
            ],
        )
        assert list(nested.flattened()) == [("['a']['b']", inner)]

    def test_multiline_explanations_are_indented(self):
        inner = Constant(explanation="one\ntwo")
        nested = Nested(differences=[("['a']", inner)])
        assert nested.explain() == dedent(
            """
            ['a']:
              one
              two
            """,
        ).strip("\n")

    def test_reversed(self):
        nested = Nested(differences=[("['a']", Unequal(one=1, two=2))])
        assert nested.reversed() == Nested(
            differences=[("['a']", Unequal(one=2, two=1))],
        )


class TestDiffableProtocol:
    def test_a_diffable_object(self):
        class Something:
            def __diff__(self, other):
                return Constant(explanation="nope")  # pragma: no cover

        assert isinstance(Something(), Diffable)

    def test_a_non_diffable_object(self):
        assert not isinstance(object(), Diffable)
