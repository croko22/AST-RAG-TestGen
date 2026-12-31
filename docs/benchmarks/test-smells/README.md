# Test smells in the generated tests

**768 of the 829 saved tests could be measured; 61 could not be parsed and are left out.** All 196 tests that compile were measured. The counts follow the detector's rules, which are wrong in several ways listed [below](#known-false-results).

The tests come from the June 2026 runs with NVIDIA `meta/llama-3.3-70b-instruct`. The detector is [TestSmellDetector](https://github.com/TestSmells/TestSmellDetector) (tsDetect) v2.2.

## Average smells per test file

A value is the average number of test methods flagged in a file (but see Lazy Test below). The first eight columns are the ones in Table IV of [AgoneTest](https://arxiv.org/abs/2511.20403).

| Scope | Files | AR | EH | MG | EA | LT | UT | RO | MNT |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Compiling | 196 (EA, LT: 195) | 1.50 | 0.08 | 0.00 | 3.68 | 11.01 | 0.54 | 0.00 | 1.29 |
| All parseable | 768 (EA, LT: 753) | 1.72 | 0.55 | 0.02 | 3.67 | 10.13 | 0.93 | 0.02 | 1.24 |

AR Assertion Roulette, EH Exception Catching Throwing, MG Mystery Guest, EA Eager Test, LT Lazy Test, UT Unknown Test, RO Resource Optimism, MNT Magic Number Test.

The other smells:

| Scope | GF | SE | CTL | DA | EM | CI, DT, IT, RA, RP, ST, VT, DpT |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| Compiling | 1.48 | 0.12 | 0.04 | 0.04 | 0.01 | 0.00 each |
| All parseable | 1.37 | 0.11 | 0.05 | 0.04 | 0.01 | 0.00 each |

GF General Fixture, SE Sensitive Equality, CTL Conditional Test Logic, DA Duplicate Assert, EM Empty Test, CI Constructor Initialization, DT Default Test, IT Ignored Test, RA Redundant Assertion, RP Print Statement, ST Sleepy Test, VT Verbose Test, DpT Dependent Test. AgoneTest does not list VT or DpT.

### By project

All parseable files. `summary.csv` also has the compiling ones and every smell.

| Project | Saved | Measured | AR | EH | MG | EA | LT | UT | RO | MNT |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| commons-cli | 14 | 14 | 4.93 | 2.21 | 0.14 | 7.00 | 26.07 | 0.14 | 0.14 | 2.29 |
| commons-collections4 | 337 | 318 | 1.93 | 0.18 | 0.00 | 4.97 | 12.41 | 0.62 | 0.00 | 1.41 |
| ice4j | 170 | 162 | 0.88 | 1.41 | 0.00 | 3.37 | 8.03 | 1.13 | 0.00 | 0.63 |
| jsoup | 82 | 71 | 2.04 | 0.90 | 0.08 | 3.06 | 8.90 | 1.82 | 0.03 | 0.92 |
| morel | 140 | 118 | 1.89 | 0.13 | 0.05 | 1.69 | 7.12 | 0.99 | 0.06 | 1.23 |
| rtree | 86 | 85 | 1.47 | 0.28 | 0.02 | 1.88 | 7.76 | 1.02 | 0.01 | 1.91 |

commons-cli has no compiling test.

## Comparing with AgoneTest

The column names match, but **do not compare the values as they are**:

- The paper contradicts itself on failed builds. The note of Table IV says that they count as 0, but Section V-A says that they are left out. The numbers fit Section V-A: Llama 3.1 70B with a few-shot prompt has 7.1% build success (Table V) and 85.6% line coverage (Table IV), which is impossible if failed builds count as 0. The tables here leave out unparsed files and give compiling tests their own row.
- The paper does not give the detector version or say how it handled JUnit 5. 41% of its projects use JUnit 5.
- The projects, models and prompts differ.

## JUnit 5 changes the result

The detector only counts a method as a test if it is `public`, and it knows JUnit 4 annotations only. The script therefore gives it a temporary copy of each file in which:

- package-private `@Test` and `@BeforeEach` methods are made `public`;
- `@ParameterizedTest`, `@RepeatedTest`, `@TestFactory` and `@TestTemplate` become `@Test`;
- `@BeforeEach` becomes `@Before` and `@Disabled` becomes `@Ignore`.

No line moves. The saved tests are not changed. Without these edits (`--as-saved`):

| | Adapted | As saved |
| --- | ---: | ---: |
| Files measured | 768 | 516 |
| Parseable files in which no test is found | 0 | 252 |
| Compiling files measured | 196 | 135 |
| General Fixture, all measured files | 1.37 | 0.03 |

In 767 of the 768 adapted files, the detector found exactly as many tests as JUnit would run. The other one is described below.

## One changed threshold

v2.2 flags a Magic Number Test when the count of numbers is `>= 0`, so **every test method is flagged**. With the release as it is, MNT equals the number of tests in all 768 files, and averages 10.05 (compiling: 9.34). The script raises that threshold from 0 to 1, which means "at least one number". The [upstream code](https://github.com/TestSmells/TestSmellDetector/blob/237011609a54d840733d49072efb6cbb18503cf0/src/main/java/testsmell/smell/MagicNumberTest.java) has since changed `>=` to `>`, but has no release with the fix.

The jar is not modified. All other thresholds are the defaults.

## Manual check

Twelve measured files were read line by line against their rows in `per-test.csv`. "Rule" means the count follows the detector's rule; the last column says where that rule or its code is wrong.

| File under `results/nvidia/` | Counts | Wrong results |
| --- | --- | --- |
| `commons-cli/run_c308f3baea32/OptionValidatorTest.java` | LT 5 | None. The four `@ParameterizedTest` methods were counted. |
| `commons-collections4/run_0156/AbstractPredicateTest.java` | LT 4, UT 1 | UT is false: a `public test()` method of a nested helper class was counted as a test (5 tests found, 4 real). |
| `commons-collections4/run_0166/ExceptionPredicateTest.java` | EA 2, LT 5 | One EA test only calls the same method twice. LT 5 is more than the 3 tests. |
| `commons-collections4/run_0266/ArrayListValuedHashMapTest.java` | AR 2, DA 1, LT 2, MNT 3 | GF 0 is wrong: four tests use a local variable with the field's name, not the fixture. |
| `commons-collections4/run_0312/HashMultiSetTest.java` | AR 2, EH 1, GF 2, MNT 1 | EA 0 and LT 0 ignore inherited methods such as `add` and `size`. |
| `ice4j/run_0027/AlternateServerAttributeTest.java` | GF 1, RA 1 | None. |
| `jsoup/run_0002/CleanerTest.java` | AR 1, LT 6 | AR should be 2: `assertNotEquals` is not treated as an assertion. |
| `jsoup/run_0020/DataNodeTest.java` | AR 2, EA 2, EM 2, GF 2, LT 6, UT 5 | Rule. Calls to the package-private `outerHtmlHead` do not count for EA or LT. |
| `morel/run_0108/FileTest.java` | MG 3, RO 4 | All false: `File` is a morel interface, not `java.io.File`. RO also counts the setup method. LT 0 is wrong: interface methods are not seen. |
| `rtree/run_0030/VisualizerTest.java` | AR 2, EH 3, LT 5, UT 3, MNT 2, MG 1, RO 1 | MG and RO are false: the `File` is a Mockito mock. EH flags a plain `throws` clause. |
| `rtree/run_0032/SplitterRStarTest.java` | AR 3, CTL 1, LT 6 | None. |
| `rtree/run_0039/PointTest.java` | none | None. |

## Known false results

- **Lazy Test counts calls, not tests.** It adds one for every call to a method that two or more tests use. It is larger than the number of tests in 261 of 753 files. Do not read it as a share of tests.
- **Eager Test counts repeated calls** to one method as if they were different methods.
- **Eager Test and Lazy Test miss calls.** They only see methods declared `public` or `protected` in the one class file, so inherited, interface and package-private methods are mostly missed.
- **Assertion Roulette and Duplicate Assert** do not know `assertNotEquals`, `assertInstanceOf`, `assertAll` and other newer assertions. JUnit 5 puts the message last, while the detector reads the first argument as the message, so a three-argument call such as `assertEquals(a, b, delta)` counts as having one.
- **Unknown Test** flags tests that only use Mockito `verify`.
- **Mystery Guest and Resource Optimism** match type names only. Only 9 files are flagged. In four of them the types are project classes or a mock (`Context` twice, morel's `File`, a mocked `File`).
- **Verbose Test and Dependent Test cannot fire** with the default thresholds and code of v2.2, so their 0 means nothing.

## Files that were not measured

`unparsed.csv` lists the 61 files with the parser's message. All 44 files with Markdown fences are among them. The detector uses JavaParser 3.2.4, which predates newer Java syntax.

The detector and `javac` mostly agree: 60 of these files are also syntax errors for `javac`, and one is not. The detector also parses three files that `javac` rejects as invalid Java.

15 measured files have no class under test, because no source file has a matching name (or two do). Their EA and LT are empty and not averaged.

## Reproduce

Needs git and a JDK (17 was used). It makes no model calls and took under a minute here with the sources already cloned.

```bash
python scripts/measure_test_smells.py --workdir /tmp/test-smells
```

It downloads the [v2.2 release jar](https://github.com/TestSmells/TestSmellDetector/releases/download/v2.2/TestSmellDetector.jar) and stops unless its SHA-256 is `6a12de6d1613c7ee9e845a2b69d876834f8ee98379e85d38c0e6027f7110f7bc`. GitHub publishes no digest for it, so this value was computed from the download. The jar is GPL-3.0 and is not committed.

It clones each project at the commit used for the [compile rate](../compile-rate/README.md), or reads existing clones with `--sources <folder>`. Compile status comes from that measurement. A small Java program in the script calls the jar's classes, because the jar's own command line stops at the first file it cannot parse. Apart from MNT, its counts matched that command line on all 768 files.

## Limits

- The check of 12 files is small and was not done by a second person. It does not give an error rate.
- The unit is a whole file with about 10 tests (compiling: 9.3), so larger files collect more smells.
- Most saved tests do not compile. Smells in them describe text that cannot run.
- 180 tests from four other projects were not kept, as for the compile rate.
