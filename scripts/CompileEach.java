import java.io.OutputStream;
import java.io.StringWriter;
import java.net.URI;
import java.nio.file.*;
import java.util.*;
import javax.tools.*;

/**
 * Compiles every source of a list alone, in one JVM, and prints all its errors.
 *
 * Input lines: id TAB classpath-file TAB file-name TAB source-path.
 * Output lines: id TAB line TAB error key TAB message. A source that compiles prints
 * "id TAB 0 TAB ok TAB". Messages use full type names, so "Node" is never ambiguous.
 *
 * With "--jdk-types" it prints the names of the java.* types instead.
 */
public class CompileEach {
    private static final List<String> OPTIONS = List.of(
            "-proc:none", "-nowarn", "-implicit:none", "-Xmaxerrs", "1000",
            "-XDdiags.formatterOptions=-simpleNames,-where");

    public static void main(String[] args) throws Exception {
        if (args[0].equals("--jdk-types")) {
            printJdkTypes();
            return;
        }
        JavaCompiler compiler = ToolProvider.getSystemJavaCompiler();
        Map<String, StandardJavaFileManager> managers = new HashMap<>();
        for (String line : Files.readAllLines(Path.of(args[0]))) {
            String[] f = line.split("\t");
            if (!managers.containsKey(f[1])) managers.put(f[1], managerFor(compiler, Path.of(f[1])));
            String code = Files.readString(Path.of(f[3]));
            JavaFileObject source = new SimpleJavaFileObject(
                    URI.create("string:///" + f[2]), JavaFileObject.Kind.SOURCE) {
                @Override public CharSequence getCharContent(boolean ignore) { return code; }
            };
            DiagnosticCollector<JavaFileObject> found = new DiagnosticCollector<>();
            boolean ok = compiler.getTask(new StringWriter(), discard(managers.get(f[1])), found,
                    OPTIONS, null, List.of(source)).call();
            int errors = 0;
            for (Diagnostic<? extends JavaFileObject> d : found.getDiagnostics()) {
                if (d.getKind() != Diagnostic.Kind.ERROR) continue;
                errors++;
                System.out.println(f[0] + "\t" + d.getLineNumber() + "\t" + d.getCode() + "\t"
                        + d.getMessage(Locale.ENGLISH).replaceAll("\\s+", " "));
            }
            if (ok != (errors == 0)) throw new IllegalStateException("no diagnostics for " + f[0]);
            if (ok) System.out.println(f[0] + "\t0\tok\t");
        }
    }

    private static StandardJavaFileManager managerFor(JavaCompiler compiler, Path classpath)
            throws Exception {
        StandardJavaFileManager manager = compiler.getStandardFileManager(null, null, null);
        List<Path> entries = new ArrayList<>();
        for (String entry : Files.readString(classpath).strip().split(java.io.File.pathSeparator)) {
            if (!entry.isBlank()) entries.add(Path.of(entry));
        }
        manager.setLocationFromPaths(StandardLocation.CLASS_PATH, entries);
        return manager;
    }

    /** Drops class files, so no compiled test is visible to the next one. */
    private static JavaFileManager discard(StandardJavaFileManager manager) {
        return new ForwardingJavaFileManager<JavaFileManager>(manager) {
            @Override public JavaFileObject getJavaFileForOutput(
                    Location location, String name, JavaFileObject.Kind kind, FileObject sibling) {
                URI uri = URI.create("mem:///" + name.replace('.', '/') + kind.extension);
                return new SimpleJavaFileObject(uri, kind) {
                    @Override public OutputStream openOutputStream() {
                        return OutputStream.nullOutputStream();
                    }
                };
            }
        };
    }

    private static void printJdkTypes() throws Exception {
        FileSystem image = FileSystems.getFileSystem(URI.create("jrt:/"));
        List<Path> roots = new ArrayList<>();
        try (var modules = Files.list(image.getPath("modules"))) {
            modules.map(m -> m.resolve("java")).filter(Files::isDirectory).forEach(roots::add);
        }
        for (Path root : roots) {
            try (var files = Files.walk(root)) {
                files.map(p -> p.subpath(2, p.getNameCount()).toString())
                        .filter(p -> p.endsWith(".class") && !p.contains("$"))
                        .map(p -> p.replace(".class", "").replace('/', '.'))
                        .sorted().forEach(System.out::println);
            }
        }
    }
}
