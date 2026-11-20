"""整形の部品（用語集の絞り込み、規則ベースの系、プロンプトの組み立て）の確認。mlxを使わない。"""

import json

from voiceime.formatter.glossary import GlossaryEntry, entry_from_record, load_glossary, select_glossary
from voiceime.formatter.prompt import SYSTEM_PROMPT, render_prompt, render_training_pair
from voiceime.formatter.rules import format_with_rules

GLOSSARY = [
    GlossaryEntry("PyTorch", ("パイトーチ",)),
    GlossaryEntry("Dataset", ("データセット",)),
    GlossaryEntry("Kubernetes", ("クバネティス", "クーベネティス")),
    GlossaryEntry("uv", ("ユーブイ",)),
    GlossaryEntry("Slack", ("スラック",)),
]


def test_load_glossary_merges_several_files(tmp_path):
    # 学習用の用語集と本人用の用語集を並べて読み、同じ表記の読みはまとめる。
    train = tmp_path / "train.jsonl"
    user = tmp_path / "user.jsonl"
    train.write_text(json.dumps({"surface": "DETR", "readings": ["ディーイーティーアール"]}) + "\n", encoding="utf-8")
    user.write_text(
        json.dumps({"surface": "DETR", "readings": ["ディーター"], "split": "user"}) + "\n"
        + json.dumps({"surface": "Hungarian Matching", "readings": ["ハンガリアンマッチング"], "split": "user"}) + "\n",
        encoding="utf-8",
    )
    assert load_glossary(train, user) == [
        GlossaryEntry("DETR", ("ディーイーティーアール", "ディーター")),
        GlossaryEntry("Hungarian Matching", ("ハンガリアンマッチング",)),
    ]


def test_entry_accepts_reading_and_readings():
    assert entry_from_record({"surface": "A", "reading": "エー"}).readings == ("エー",)
    assert entry_from_record({"surface": "A", "readings": ["エー", "エイ"]}).readings == ("エー", "エイ")


def test_select_matches_katakana_and_latin():
    """読みはカタカナ区間、surfaceは英字区間で用語集へ一致する。"""
    selected = select_glossary("パイトーチのデータセトと、kubernetes", GLOSSARY)
    assert {e.surface for e in selected} == {"PyTorch", "Dataset", "Kubernetes"}


def test_select_does_not_convert_hiragana_text_to_katakana():
    """ひらがなで書かれた読みをカタカナ読み一致として選ばない。"""
    assert select_glossary("ぱいとーち", GLOSSARY[:1]) == []


def test_select_respects_max_entries():
    assert len(select_glossary("パイトーチとデータセットとスラック", GLOSSARY, max_entries=2)) == 2


def test_rules_remove_fillers_and_replace_terms():
    assert format_with_rules("えーと、パイトーチのその、データセットを使います", GLOSSARY) == "PyTorchのDatasetを使います。"


def test_rules_replace_only_exact_katakana_readings():
    """実際の2区間文ではGitHubだけを置き換え、近い読みのDockerやMATHへ誤置換しない。"""
    glossary = [
        GlossaryEntry("GitHub", ("ギットハブ",)),
        GlossaryEntry("Docker", ("ドッカー",)),
        GlossaryEntry("MATH", ("マス",)),
    ]
    spoken = "ギットハブにプッシュしました。ロッカーを再起動します。"

    assert format_with_rules(spoken, glossary) == "GitHubにプッシュしました。ロッカーを再起動します。"
    assert {entry.surface for entry in select_glossary(spoken, glossary)} == {"GitHub", "Docker"}


def test_rules_do_not_replace_fuzzy_mish_reading():
    """曖昧検索が拾うMishの読みでも、規則整形ではプッシュを置き換えない。"""
    glossary = [GlossaryEntry("Mish", ("ミッシュ",))]

    assert select_glossary("プッシュしました", glossary) == glossary
    assert format_with_rules("プッシュしました", glossary) == "プッシュしました。"


def test_short_reading_replaces_only_an_exact_katakana_run():
    """2文字以下の読みは、カタカナ区間全体が同じ場合だけ置換する。"""
    glossary = [GlossaryEntry("MATH", ("マス",))]

    assert format_with_rules("マスです", glossary) == "MATHです。"
    assert format_with_rules("します", glossary) == "します。"


def test_rules_keep_demonstrative_without_comma():
    assert format_with_rules("あの本を読みます", []) == "あの本を読みます。"


class _SystemIgnoringTokenizer:
    """system役の内容を固定文に差し替えるtemplate（llm-jp-3と同じ挙動）を真似る。"""

    bos_token = "<s>"
    eos_token = "</s>"

    def apply_chat_template(self, messages, tokenize, add_generation_prompt, **kwargs):
        text = "<s>"
        for m in messages:
            if m["role"] == "system":
                text += "固定の指示"
            elif m["role"] == "user":
                text += "\n### 指示:\n" + m["content"]
            else:
                text += "\n### 応答:\n" + m["content"] + "</s>"
        return text + ("\n### 応答:\n" if add_generation_prompt else "")


def test_prompt_moves_instruction_when_template_drops_system():
    tokenizer = _SystemIgnoringTokenizer()
    assert SYSTEM_PROMPT in render_prompt(tokenizer, "テスト", GLOSSARY[:1])
    prompt, completion = render_training_pair(tokenizer, "テスト", GLOSSARY[:1], "正解。")
    assert SYSTEM_PROMPT in prompt and completion == "正解。</s>"
