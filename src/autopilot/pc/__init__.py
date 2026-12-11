"""PC を読むだけで、その人の KB を作る(docs/PC_KB_DESIGN.md)。

決まり(3.1): PC のファイルを触るのは `safe_fs`(読むだけ)、書くのは `sink`(KB と 作業 の根の中だけ)。
ほかのモジュールは、open・os.remove・shutil・Path.write_* などを直接呼ばない(tests/test_pc_readonly.py が AST で見張る)。
"""
