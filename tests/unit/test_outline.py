"""How a dependency is written in the prompt."""

from __future__ import annotations

from textwrap import dedent

import pytest

from core.parsing import outline as java_outline
from core.prompt_builder import PromptBuilder
from rag.retriever import DependencyResolver, JavaFileRetriever


def outline(source: str) -> str:
    return java_outline.outline(dedent(source))


def test_class_shows_what_a_test_needs_to_create_and_call_it():
    source = """
        package a;

        import java.util.*;

        /** Docs. */
        @Entity(name = "x")
        public abstract class Repo<K extends Comparable<K>, V>
                extends Base<K> implements Store<K, V>, AutoCloseable {
            public static final int MAX = 10, MIN = compute();
            protected V last;
            private Map<K, V> cache = new HashMap<>();
            static { System.out.println("x"); }

            public Repo(int size, String... names) throws java.io.IOException { this(size); }
            private Repo(int size) { }

            /* explains */
            @Override
            public <T extends V> List<T> find(@Nullable final K key, // the key
                                              byte[][] raw) throws NotFound, Closed {
                return null;
            }
            protected abstract int[] sizes();
            static void reset() { }
            private void hidden() { }
        }
        """

    assert outline(source) == dedent(
        """\
        @Entity(name = "x") public abstract class Repo<K extends Comparable<K>, V> extends Base<K> implements Store<K, V>, AutoCloseable {
            public static final int MAX, MIN;
            protected V last;
            public Repo(int size, String... names) throws java.io.IOException;
            private Repo(int size);
            public <T extends V> List<T> find(final K key, byte[][] raw) throws NotFound, Closed;
            protected abstract int[] sizes();
            static void reset();
        }"""
    )


def test_interface_keeps_its_kind_and_its_method_modifiers():
    source = """
        public interface Port extends Source, Sink {
            int LIMIT = 5;
            String read(int id) throws Failure;
            default void close() { }
            static Port of() { return null; }
            private void helper() { }
        }
        """

    assert outline(source) == dedent(
        """\
        public interface Port extends Source, Sink {
            int LIMIT;
            String read(int id) throws Failure;
            default void close();
            static Port of();
        }"""
    )


def test_enum_lists_its_constants_without_arguments_or_bodies():
    source = """
        public enum Color implements Coded {
            /** Warm. */
            @Deprecated RED(1),
            BLUE(2) { @Override int code() { return 0; } };

            private final int code;
            Color(int code) { this.code = code; }
            int code() { return code; }
        }
        """

    assert outline(source) == dedent(
        """\
        public enum Color implements Coded {
            RED, BLUE;
            Color(int code);
            int code();
        }"""
    )


def test_enum_with_only_constants():
    assert outline("enum Side { LEFT, RIGHT }") == "enum Side {\n    LEFT, RIGHT;\n}"


def test_record_shows_its_components():
    source = """
        public record Point(int x, int y) implements Shape {
            public Point { check(x); }
            public Point(int x) { this(x, 0); }
            public double norm() { return 0; }
        }
        """

    assert outline(source) == dedent(
        """\
        public record Point(int x, int y) implements Shape {
            public Point(int x);
            public double norm();
        }"""
    )


def test_annotation_type_keeps_its_defaults():
    source = '@interface Tag { String value() default "x"; Level level() default @Level; }'

    assert outline(source) == dedent(
        """\
        @interface Tag {
            String value() default "x";
            Level level() default @Level;
        }"""
    )


def test_nested_types_stay_inside_their_owner():
    source = """
        public class Outer {
            public void run() { }
            public static class Builder {
                public Builder with(int x) { return this; }
                enum Mode { ON, OFF }
            }
            private static class Hidden { public void no() { } }
            interface Callback { void done(); }
        }
        """

    assert outline(source) == dedent(
        """\
        public class Outer {
            public void run();
            public static class Builder {
                public Builder with(int x);
                enum Mode {
                    ON, OFF;
                }
            }
            interface Callback {
                void done();
            }
        }"""
    )


@pytest.mark.parametrize("source", ["", "package a;", "@NullMarked package a;"])
def test_file_without_a_type_has_no_outline(source):
    assert outline(source) == ""


def test_public_methods_match_the_source_and_name_nested_owners():
    source = """
        public class Outer {
            public String[] names(int[] ids, String... more) { return null; }
            void internal() { }
            public Outer() { }
            public static class Builder { public Outer build() { return null; } }
            static class Quiet { void no() { } static class Deep { public void yes() { } } }
            private static class Hidden { public void no() { } }
            interface Callback { void done(); }
            @Override public String toString() { return ""; }
        }
        """

    assert java_outline.public_methods(dedent(source)) == [
        "public String[] names(int[] ids, String... more);",
        "public String toString();",
        "// Outer.Builder",
        "public Outer build();",
        "// Outer.Quiet.Deep",
        "public void yes();",
        "// Outer.Callback",
        "void done();",
    ]


def test_context_of_a_small_project(tmp_path):
    files = {
        "Service": "import java.util.List;\npublic class Service { Store s; Level l; Item i; }",
        "Store": "import java.util.List;\n"
        "public class Store { public Store(Item[] items) { } List<Item> all() { return null; } }",
        "Level": "enum Level { LOW, HIGH }",
        "Item": "public interface Item extends Comparable<Item> { String id(); }",
    }
    for name, body in files.items():
        (tmp_path / f"{name}.java").write_text(f"package app;\n{body}", encoding="utf-8")
    retriever = JavaFileRetriever(str(tmp_path))
    builder = PromptBuilder(retriever, DependencyResolver(retriever))

    _, context = builder.build_prompt(str(tmp_path / "Service.java"))

    assert context == dedent(
        """\
        ## Public Methods of the Class Under Test
        // MÉTODOS PÚBLICOS DE Service (usa SOLO estos en los tests):


        ## Dependency Context
        // Store
        package app;

        public class Store {
            public Store(Item[] items);
            List<Item> all();
        }

        // Level
        package app;

        enum Level {
            LOW, HIGH;
        }

        // Item
        package app;

        public interface Item extends Comparable<Item> {
            String id();
        }
        """
    )
