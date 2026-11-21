"""整形の部品（用語集の絞り込み、規則ベースの系、プロンプトの組み立て）の確認。mlxを使わない。"""

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

from voiceime.formatter.glossary import (
    GlossaryEntry,
    entry_from_record,
    load_glossary,
    select_glossary,
    select_glossary_with_priority,
    select_screen_glossary,
)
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


def test_select_screen_glossary_is_case_insensitive_and_respects_english_boundaries():
    """英字用語の大文字小文字を無視し、別の英字語に含まれる部分は選ばない。"""
    entries = [
        GlossaryEntry("Git", ("ギット",)),
        GlossaryEntry("GitHub", ("ギットハブ",)),
        GlossaryEntry("Dataset", ("データセット",)),
        GlossaryEntry("音声認識", ()),
    ]

    selected = select_screen_glossary(
        "Using GITHUBとGitHub2, DatasetBuilder and dataset、音声認識の設定", entries
    )

    assert [entry.surface for entry in selected] == ["GitHub", "Dataset", "音声認識"]


def test_priority_glossary_prefers_screen_related_entries_within_limit():
    """画面優先語を先に並べ、通常候補を補って指定上限を守る。"""
    entries = [GlossaryEntry("PyTorch", ()), GlossaryEntry("GitHub", ()), GlossaryEntry("Docker", ())]
    selected = select_glossary_with_priority("PyTorch GitHub Docker", entries, [entries[2]], max_entries=2)

    assert selected == [entries[2], entries[0]]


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


def test_generation_stops_on_new_repetition_and_records_reason(monkeypatch):
    """Metalを使わない偽MLXで、異常反復の直後に生成を止めたことを確かめる。"""
    mlx = ModuleType("mlx")
    mlx.__path__ = []
    mx = ModuleType("mlx.core")
    mx.array = lambda value: value
    mx.get_peak_memory = lambda: 0
    mlx.core = mx

    mlx_lm = ModuleType("mlx_lm")
    mlx_lm.__path__ = []
    mlx_lm.load = lambda _path: None
    mlx_lm.stream_generate = None
    mlx_lm_models = ModuleType("mlx_lm.models")
    mlx_lm_models.__path__ = []
    mlx_lm_cache = ModuleType("mlx_lm.models.cache")
    mlx_lm_cache.make_prompt_cache = lambda _model: []
    monkeypatch.setitem(sys.modules, "mlx", mlx)
    monkeypatch.setitem(sys.modules, "mlx.core", mx)
    monkeypatch.setitem(sys.modules, "mlx_lm", mlx_lm)
    monkeypatch.setitem(sys.modules, "mlx_lm.models", mlx_lm_models)
    monkeypatch.setitem(sys.modules, "mlx_lm.models.cache", mlx_lm_cache)

    module_name = "voiceime.formatter._test_engine"
    engine_path = Path(__file__).parents[2] / "src/voiceime/formatter/engine.py"
    spec = importlib.util.spec_from_file_location(module_name, engine_path)
    assert spec is not None and spec.loader is not None
    formatter_module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, module_name, formatter_module)
    spec.loader.exec_module(formatter_module)

    chunks = []
    yielded = []
    generation_options = {}

    def fake_stream_generate(*_args, **options):
        """生成chunkを順に返し、消費された数と上限を記録する。"""
        generation_options.update(options)
        for index, chunk in enumerate(chunks, start=1):
            yielded.append(chunk)
            yield SimpleNamespace(
                text=chunk,
                generation_tokens=index,
                prompt_tps=5.0,
                generation_tps=10.0,
                finish_reason=None,
            )

    formatter_module.render_prompt = lambda _tokenizer, _text, _glossary: "prompt"
    formatter_module.stream_generate = fake_stream_generate
    formatter = object.__new__(formatter_module.MlxFormatter)
    formatter.model = object()
    formatter.tokenizer = SimpleNamespace(encode=lambda _text, add_special_tokens=False: [0] * 100)
    formatter._prefix_tokens = []
    formatter._prefix_cache = None
    formatter._encode = lambda _text: [1, 2, 3]

    for raw_text, repetition in [
        ("HellaSwagのクエリを照合します。", "、、、、、"),
        ("Core i7のフラッシュです。", "その、" * 4),
    ]:
        chunks = [raw_text, repetition, "この応答は読まれない"]
        yielded = []
        generation_options = {}

        result = formatter.format(raw_text, [])

        assert yielded == chunks[:2]
        assert result.text == raw_text + repetition
        assert result.finish_reason == "repetition"
        assert generation_options["max_tokens"] == 150
