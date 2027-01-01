import java.io.StringWriter;
import java.net.URI;
import java.nio.file.*;
import java.util.*;
import javax.tools.*;

/**
 * Compiles each source of a list alone, in one JVM, and prints every error.
 *
 * Input lines: id TAB classpath-file TAB file-name TAB source-path. Output lines:
 * id TAB error key (OK when it compiles) TAB message TAB source line.
 */
public class ListErrors {
    public static void main(String[] args) throws Exception {
        JavaCompiler compiler = ToolProvider.getSystemJavaCompiler();
        Map<String, StandardJavaFileManager> managers = new HashMap<>();
        Path out = Files.createTempDirectory("compile_all_");
        for (String line : Files.readAllLines(Path.of(args[0]))) {
            String[] f = line.split("\t");
            StandardJavaFileManager manager = managers.get(f[1]);
            if (manager == null) {
                manager = compiler.getStandardFileManager(null, null, null);
                List<Path> entries = new ArrayList<>();
                for (String e : Files.readString(Path.of(f[1])).strip().split(";")) {
                    if (!e.isBlank()) entries.add(Path.of(e));
                }
                manager.setLocationFromPaths(StandardLocation.CLASS_PATH, entries);
                manager.setLocationFromPaths(StandardLocation.CLASS_OUTPUT, List.of(out));
                managers.put(f[1], manager);
            }
            String code = Files.readString(Path.of(f[3]));
            JavaFileObject source = new SimpleJavaFileObject(
                    URI.create("string:///" + f[2]), JavaFileObject.Kind.SOURCE) {
                @Override public CharSequence getCharContent(boolean ignore) { return code; }
            };
            DiagnosticCollector<JavaFileObject> found = new DiagnosticCollector<>();
            // -implicit:none and a class path without sources keep every test isolated.
            boolean ok = compiler.getTask(new StringWriter(), discard(manager), found,
                    List.of("-proc:none", "-nowarn", "-Xmaxerrs", "1000", "-implicit:none"),
                    null, List.of(source)).call();
            String[] src = code.split("\n", -1);
            int errors = 0;
            for (Diagnostic<? extends JavaFileObject> d : found.getDiagnostics()) {
                if (d.getKind() != Diagnostic.Kind.ERROR) continue;
                errors++;
                int n = (int) d.getLineNumber();
                String text = n > 0 && n <= src.length ? src[n - 1].strip() : "";
                System.out.println(f[0] + "\t" + d.getCode() + "\t" + d.getMessage(Locale.ENGLISH).replaceAll("\\s+", " ") + "\t" + text.replace("\t", " "));
            }
            if (errors == 0) System.out.println(f[0] + "\tOK\t\t");
            System.out.flush();
        }
    }

    /** Drops class files, so no compiled test is visible to the next one. */
    private static JavaFileManager discard(StandardJavaFileManager manager) {
        return new ForwardingJavaFileManager<JavaFileManager>(manager) {
            @Override public JavaFileObject getJavaFileForOutput(
                    Location location, String name, JavaFileObject.Kind kind, FileObject sibling) {
                return new SimpleJavaFileObject(URI.create("mem:///" + name.replace('.', '/') + kind.extension), kind) {
                    @Override public java.io.OutputStream openOutputStream() {
                        return java.io.OutputStream.nullOutputStream();
                    }
                };
            }
        };
    }
}
