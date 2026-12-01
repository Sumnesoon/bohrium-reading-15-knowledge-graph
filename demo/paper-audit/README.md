# 论文参数和图表核对

本演示从两篇论文随附的 JATS XML 提取训练设置和原表 F1。运行脚本会检查表头、实验条件、数值锚点和模型排序，并输出参数 JSON、数据 CSV 和三联图。

```bash
python -m pip install Pillow==12.3.0
python tools/verify_paper_tables.py --input demo/input --output demo/paper-audit
```

- EDT 的 TACRED 消融实验见原文表 2。BERT、ELECTRA 和 RoBERTa 加入 EDT 后分别提高 0.6、0.4 和 1.7 个 F1 百分点。三联图左侧展示原表中的两组结果。[EDT 论文表 2](https://pmc.ncbi.nlm.nih.gov/articles/PMC11419662/#table-2)
- PCRE 原文表 1、2 改变未见测试关系数量，三联图的中、右两侧沿用该横轴。取原论文图 4 使用的 FewRel 40 类和 TACRED 20 类时，原表中 PCRE 的 F1 分别为 71.91% 和 66.72%。原图 4 的横轴是每种训练关系使用的样本数，从 20 到全部样本。目视核对原图，两组数据的全部样本端都与原表同为 PCRE、MultiPrompt、MTB 的顺序。折线斜率对应不同的自变量，分别解读。[PCRE 原文表 1、2 和图 4](https://www.mdpi.com/1099-4300/28/1/69)
- 图谱图展示论文实体、关系和出处。参数和数值图从已发表的原表生成。复核范围为文本、表格和图 4 的可见排序。

[训练参数](parameters.json) · [F1 数据](reported-f1.csv) · [重绘图](reported-f1.png)
