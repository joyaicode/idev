# Java 领域（按仓）

以**当前仓** compiler 为准。不要把某一个产品的语言级别写成 idev 默认。compiler=8 的仓：无 `record` / `var` / text block。四准则正文在该仓自己的编码规约页。

## 语言级别（以仓为准）

1. 先看该仓 `pom.xml` / `maven.compiler.release|source|target` / Spring `java.version`。
2. compiler=8 的仓按 Java 8 写；分析器 JDK（如 `qodana.yaml` 的 `projectJDK: 17`）不授权把业务代码写成更高语法。
3. 升 11/17 的仓以该仓 compiler 为准，并在该仓规约写明。
4. **不要**在 compiler=8 的仓用 `List.of` / `record` / `var` / text block。

**编辑器 / Qodana 卫生：compiler=8 时现行真源就是本页。** 仓内四准则页若尚未同步，以本页 Qodana 表为准，不要默默升语法。

1. **收敛文件** — Query / Result / Exception / 小枚举嵌在公开接口或同文件；禁止 `model/` 下一文件一类。
2. **语法糖减代码** — 接口 `default`、Lombok `@Value`/`@Builder`、静态工厂、包可见工具、lambda / 钻石 `<>` / 经典 `switch`。不要匿名 Consumer、不要 `new ArrayList<String>()`、不要 `Integer.valueOf` / `.intValue()`、不要 switch 表达式。覆盖 `@NonNullApi` 用 `javax.annotation.Nonnull`。无用 import / 无用方法当场删。
3. **禁止贫血** — 校验、归一、派生状态跟类型走。只有 get/set、没有业务信息的哑对象不要新开文件。`*Mappings` 只做协议形状，不做健康度 / 就绪 / 状态机。阶段判据见 [coding.md](coding.md) 底线 5。
4. **接口 + SPI** — 调用方只依赖公开接口。整类替换用 MissingBean；追加用多例 SPI。层内适配器不泄漏给 Controller / 产品代码。

YAGNI：单实现先写具体类型，不滥抽 `IXxx`。新能力：公开接口 + 默认实现 + `enabled` + enabled/disabled `*IT`。

编码规范入口见 [coding.md](coding.md) §0；全表见 [coding-tables.md](coding-tables.md)。本页只留四准则摘要与（compiler=8 时）Qodana 表。产品接入层取值不写在本页；有 pilot 时见该 pack。

## 编辑器 / Qodana（compiler=8，禁止留低端提示）

写完 Java 先当 `qodana.starter` 会扫，并打开 Problems。`qodana.yaml` 的 `projectJDK` 可能高于语言级别，**代码仍按该仓 compiler 写**。下列黄条在 compiler=8 仓视为未完成，禁止留下。

| 提示（中文） | 改法（Java 8） |
|------|------|
| 方法从未使用 | 删掉，或本文件立刻用上。禁止留「以后用」 |
| 不必要的装箱 | 不要 `Integer.valueOf(n)` / `Boolean.valueOf`；`return n` 即可 |
| 不必要的拆箱 | 不要 `.intValue()` / `.booleanValue()`；比较落到 `int`，或走类型自己的包含方法 |
| 用 `==` 比较对象内容 | 身份用 `==`，值比较用 `equals`；相等语义（值相等 / 身份相等）在契约里写明 |
| 显式类型参数可被替换为 `<>` | `new HashMap<>()`，禁止 `new HashMap<String, String>()` |
| 显式类型参数可以推断 | `Collections.emptySet()`，禁止 `Collections.<String>emptySet()` |
| 可替换为 `Map.computeIfAbsent()` | `get` + null 再 `put` 改成 `computeIfAbsent(k, x -> new HashSet<>())` |
| 可替换为集合工厂方法 | 只用 `Collections.empty*` / `singleton` / `unmodifiable*`。**禁止** `List.of` / `Set.of` / `Map.of` |
| `Collections.sort()` 可被替换为 `List.sort()` | `due.sort(cmp)`。自然序用 `list.sort(Comparator.naturalOrder())` |
| 可被替换为 `Comparator.comparing` | `(a, b) -> a.f.compareTo(b.f)` 写成 `Comparator.comparing(a -> a.f)` |
| 在循环中调用 `Thread.sleep()` | 间隔等待用 `TimeUnit.MILLISECONDS.sleep`。停机仍靠中断醒来 |
| 类似的日志消息 | 同一段里两句相同的日志改成能区分的句子 |
| 方法的返回值从未被使用过 | 改成 `void`，删掉只为返回而数的计数 |
| 无用 import | 当场删 |

| 必做 | 不要 |
|------|------|
| 构造 `new Foo<>()`；能推断则 `Collections.emptyList()` 不写 `<T>` | 声明上剥掉 `Optional<T>` / `Stream<T>`（那不是钻石） |
| 无用 import / 无用方法当场删 | 为「看起来整齐」留着未引用类型或未调用方法 |
| 简单 getter/setter 用 Lombok（该模块**已有** lombok） | 无 lombok 的模块为消提示硬加 `@Getter`；有自定义空合并/拷贝的 getter 不要 `@Getter` |
| 覆盖 Spring `@NonNullApi` 的形参标 **`javax.annotation.Nonnull`**（JSR-305） | 只写 `org.springframework.lang.NonNull`：`qodana.starter` 的 `NullableProblems` 仍会报 |
| 公开方法 / `@Bean` 的返回类型必须是 **public** | 包可见类型从 public SPI 漏出（`ClassEscapesItsScope`） |
| `!stream.anyMatch` → `noneMatch`；手写大小比较 → `Math.max` / `Math.min`；匿名 `Runnable` → lambda | 为「更明确」保留恒真/恒假的 `== null`（如 `Resource[] getResources`、已归一的 `queryMap` / `emptyList()`） |
| 上游已判 `Boolean == null` 后直接用 boolean | 无必要的 `Boolean.TRUE.equals`；`catch (X e) { throw e; }`（后面的 catch 本就不会吃到 `X`） |
| String / enum 多分支配 **经典 `switch`**（`case x:`）；辅助类嵌进主类；覆盖已弃用 Servlet 方法时自己标 `@Deprecated` | `->` / switch 表达式；同文件第二份顶层 class；只写不读的 `ByteArrayOutputStream` |

启动类上 Eureka / Feign 解析失败若是 **Qodana 模块 classpath**，不要为消 Sanity 撕生产注解。


## 可选静态分析（仓内有则跑）

| 工具 | 何时 | 说明 |
|------|------|------|
| Checkstyle / Spotless | 仓内已配插件 | 格式/命名；不替代 [coding-tables.md](coding-tables.md) §1/§2 |
| PMD | 仓内已配 | 坏味道；命中用 `C#` 记入 review |
| SpotBugs / Find Security Bugs | 仓内已配 | bug 模式；同上 |
| Error Prone | 仓内已配 | 编译期检查 |

仓内已配则跑。未配置的工具**不要**为消 idev 门禁临时堆进父 POM。主门禁以该仓已有的静态检查为准。


## 增强扫描（Java）

`code` 和 Review 的验收是 `coding-scan.sh` 调用的 `problems-scan.sh`。它只跑随 idev 带上的插件 `scripts/plugin/java_inspect.py`。不安装 IntelliJ，不安装 JDK，也不下载。插件不在时退出码 2，输出 `UNPROVEN`，不能当成扫干净。这只插件看三件事：赋值得到的流没有放进 `try (`、本文件里没有调用的私有方法、私有方法的形参在至少两处调用里都是同一个字面量。它报 0 只说明这三件事是静的，不是 IDE Problems 面板被打开过。`java_hygiene.py` 仍是另一段正则子集。按 [coding-tables.md](coding-tables.md) §3.8：

1. `bash ~/.cursor/skills/idev/scripts/coding-scan.sh <repo>`。先看 `java hygiene` 的 blocking（钻石 `<>`、`Collections.<T>empty*()`、`valueOf`、compiler=8 的 `List.of`、`src/main` 里从未使用的简单 getter、模块已有 Lombok 时仍手写的 `return field`、`Collections.sort` → `List.sort`、`Comparator.comparing`、循环里的 `Thread.sleep`、40 行内相同的日志句子。`Collectors.<T>toList()` 只作 note）。再看 `problems`：插件的 `convention` 不是 0，或写着 `UNPROVEN`，就不算做完。单模块可再跑 `bash ~/.cursor/skills/idev/scripts/problems-scan.sh <repo> <模块目录>`。
2. 按该仓 compiler 打开对应的 `code-review-skill` Java 指南。compiler=8 打开 `java8.md`。
3. 五轴：`code-review-and-quality`；安全敏感再开 `security-and-hardening` 与 plinth `124-java-secure-coding`；**本轮改动触及共享可变状态、线程池、锁或异步路径时**，栈指南行写 `java8+并发` 并按下面「并发栈指南」过
4. 命中回写 `review.md` 的 `P#`/`C#`，不要只留外挂严重度标签

## 机械修通道（OpenRewrite，coder 第 8 步）

上表的黄条里有一组是**纯语法形状**，可用 OpenRewrite 在 LST 上机械修掉，不必逐条手改。入口是 `bash $IDEV/scripts/java-rewrite.sh --fix <仓根>`（coder 在 coding-scan 之前跑；`--probe` 只报通道）。它不改产品 pom：`mvn org.openrewrite.maven:rewrite-maven-plugin:run` 的 `dryRun` 出补丁，补丁**按本轮 CHANGED 的 Java 文件过滤后**才 `git apply`——越界段丢弃并留名，绝不写进树。

| 黄条 | recipe | 状态 |
|------|--------|------|
| 显式类型参数可被替换为 `<>` | `org.openrewrite.staticanalysis.UseDiamondOperator` | 已验证 |
| 显式类型参数可以推断（`Collections.<T>empty*`） | `org.openrewrite.staticanalysis.UnnecessaryExplicitTypeArguments` | 已验证 |
| `Collections.sort` → `List.sort` | `org.openrewrite.staticanalysis.UseListSort` | 已验证（会重排匿名类体，可接受） |
| 无用 import | `org.openrewrite.java.RemoveUnusedImports` | 已验证（插件自带） |

**不接的**（仍归 `java_hygiene` 正则 + 人）：装箱/拆箱、`Comparator.comparing`、循环 `Thread.sleep`、未用方法、Lombok getter、相似日志、`==` 比较、`computeIfAbsent`——这些要么没有形状 recipe，要么需要全程序使用分析（反射/SPI 面前会假阳性）。

**绝对排除**：`org.openrewrite.java.migrate.**` 全族（会注入 `var`/`List.of`/switch 表达式，compiler=8 仓违法）、`CommonStaticAnalysis` 伞形 recipe（枚举不可控）、任何 `UseVar`。`java_rewrite.py` 的 `guard()` 在 mvn 调用前拒绝这些名字。

**网络与版本红线**：探测到 `mvn`（含 JDK）就跑——`java.build` 已在 P0 配方里跑 `mvn package`，用已装的 mvn 有先例；**不主动安装、不主动下载**（与 golangci-lint 探测同款）。`~/.m2` 已缓存钉死版本（插件与 rewrite-static-analysis）→ 直接跑；未缓存且 `IDEV_REWRITE_ALLOW_DOWNLOAD=1` → 允许联网拉一次；否则 `UNPROVEN`（exit 2，同 problems-scan 约定），预热走 `install-deps.sh`。**插件本身跑在 JDK 17 上，这不授权把业务代码写成更高语法**——改写产物按该仓 compiler 的语言级别走，与「qodana 的 projectJDK 不授权升语法」同款口径。

机械修之后仍要过 `java_hygiene.py` 复扫（残留 = 手修）和 coder 第 8 步的增量自测；修写不豁免 §0 交代与 review.md 留痕——`REWRITE:` 回报行就是留痕的一部分。

## 并发栈指南

触及共享可变状态、锁、线程池或异步路径的改动，按这五条过；判据翻译既有编号，不造新号：

| 查什么 | 判据 | 不要 |
|---|---|---|
| 锁的粒度与持有时间 | 持锁段内只做不变量保护，I/O 与长计算移出锁外（**C19** 同层成对的延伸） | 方法级 `synchronized` 锁 this——锁对象应是私有终对象，或改 `java.util.concurrent`（插件按此形状报 blocking） |
| 共享可变状态的可见性 | 跨线程发布的字段写明可见性手段（`volatile` / `Atomic` / final 安全发布），说不出手段就不共享（**T10**） | 「加了锁就都安全」——锁保护写、不保护发布 |
| 不可变优先 | 能用不可变对象/局部变量的不用共享可变；`ConcurrentHashMap` 里塞可变对象不解决任何问题（**T14** 可变性默认纯值） | 用并发容器装可变状态冒充线程安全 |
| 线程池容量与拒绝策略 | 池的容量、队列上限、拒绝策略写得出依据；`Executors.newFixedThreadPool` 的无界队列要点名为什么可接受 | `src/main` 里裸 `new Thread(` 起一次性线程（插件按此形状报 blocking）——用共享池或虚拟线程，并写关闭路径 |
| ThreadLocal 与生命周期 | `ThreadLocal` 在请求/任务边界显式 `remove()`，覆盖异常与提前返回路径（**C19** 释放覆盖所有路径） | 依赖线程死亡兜底清理；池化线程不死，值会串请求 |

五条都过写 `并发: 过`；命中写 `I*`，编号引上表。纯单线程代码（无共享无池无异步）写 `并发: 未触及`。
