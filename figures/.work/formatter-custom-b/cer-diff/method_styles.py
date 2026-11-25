"""整形モデルの配合比較（F3-custom、F3b-sub、F3b-bal）の図で使う条件ごとの見た目。提案手法を決めていないので強調しない。"""

import paperstyle as ps

METHOD_ORDER = ("F3-custom", "F3b-sub", "F3b-bal")
METHOD_STYLES = ps.method_styles(baselines=METHOD_ORDER)
