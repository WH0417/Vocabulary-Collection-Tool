# 离线英汉词典

`dictionary.sqlite3` 是由 [ECDICT](https://github.com/skywind3000/ECDICT) 生成的只读索引。它包含 45,071 条原形和常见变形，其中 19,261 条带至少一个考试参考标签。高考、四级、六级、考研分别对应源数据中的 `gk`、`cet4`、`cet6`、`ky`。词形可以继承原形标签。

以考试标签、常用词标记和词频排名为保留依据，取至多四条中文释义。针对 `approach`、`resilient`、`sustainable` 补充了常见中文义。考试标签来自该词典，考试机构的官方范围以其正式文件为准。

源文件与许可证锁定在 [ECDICT 版本 bc015ed2](https://github.com/skywind3000/ECDICT/tree/bc015ed2e24a7abef49fc6dbbb7fe32c1dadaf8b)。[原始 CSV](https://raw.githubusercontent.com/skywind3000/ECDICT/bc015ed2e24a7abef49fc6dbbb7fe32c1dadaf8b/ecdict.csv) 的 SHA-256 为 `1a6947e04785db63613a92e14903cdae7954f7e84860b10e68e5c7cbb3f9c3cf`。许可证随索引提供于 `ECDICT-LICENSE.txt`。

在项目目录运行以下命令可重建索引，输出文件需使用新文件名。

```powershell
python .\data\build_dictionary.py .\ecdict.csv .\data\dictionary-new.sqlite3
```
