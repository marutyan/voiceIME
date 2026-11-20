"""整形の部品（用語集の絞り込み、規則ベースの系、プロンプトの組み立て）の確認。mlxを使わない。"""

from voiceime.formatter.glossary import GlossaryEntry, entry_from_record, select_glossary
from voiceime.formatter.prompt import SYSTEM_PROMPT, render_prompt, render_training_pair
from voiceime.formatter.rules import format_with_rules

GLOSSARY = [
    GlossaryEntry("PyTorch", ("パイトーチ",)),
    GlossaryEntry("Dataset", ("データセット",)),
    GlossaryEntry("Kubernetes", ("クバネティス", "クーベネティス")),
    GlossaryEntry("uv", ("ユーブイ",)),
    GlossaryEntry("Slack", ("スラック",)),
]


def test_entry_accepts_reading_and_readings():
    assert entry_from_record({"surface": "A", "reading": "エー"}).readings == ("エー",)
    assert entry_from_record({"surface": "A", "readings": ["エー", "エイ"]}).readings == ("エー", "エイ")


def test_select_matches_katakana_hiragana_and_latin():
    selected = select_glossary("ぱいとーちのデータセトと、kubernetes", GLOSSARY)
    assert {e.surface for e in selected} == {"PyTorch", "Dataset", "Kubernetes"}


def test_select_respects_max_entries():
    assert len(select_glossary("パイトーチとデータセットとスラック", GLOSSARY, max_entries=2)) == 2


def test_rules_remove_fillers_and_replace_terms():
    assert format_with_rules("えーと、パイトーチのその、データセットを使います", GLOSSARY) == "PyTorchのDatasetを使います。"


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
