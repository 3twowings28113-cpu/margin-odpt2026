# MARGIN 監査エンジン

監査プロトコル v1.0 (GitHub 公開・凍結済み) の実装。GTFS + Pathways
フィードを読み、対象駅の定期乗換を4プロファイルで全数監査する。

## 使い方

```bash
cd engine
python3 -m margin feedcheck FEED.zip [--out DIR]     # A1-A10 フィード監査
python3 -m margin audit FEED.zip [--date YYYY-MM-DD] [--out DIR]
python3 tests/repro_toei.py                          # 再現テスト (都営)
```

`audit` の出力: `summary.json` / `pairs.csv` / `axis2.csv` /
`sensitivity.csv` / `ledger_tier1.csv` (M_pair のあるペア) /
`ledger_tier2.csv` (理由コード付きで判定母集団に入らないペア)。

## 実装している定義 (プロトコル v1.0 + 解釈注記への対応)

- **母集団・分母** (§1): 対象駅は Pathways フィードに現れる駅の和集合を
  機械生成。対象ダイヤ日は両フィード共通の最初の平日 (既定は最初の月曜、
  `--date` で固定可)。
- **接続の列挙**: 到着ごとに、他ホームへの「最初の出発便 (異なる trip、
  0 ≤ スラック ≤ 3600秒)」。これは凍結前ドライラン (torture-log-3/5) の
  定義と同一であり、都営の実測値の再現で検証している。
- **ペア/接続の分類**: direction_id ベース (ドライランの確定定義)。
  路線が異なる = inter_route、同方向 = branch (分岐・継続乗換)、
  逆方向 = reversal (付録行き、§11.1)。
- **L/U と provenance** (§3): 認定用速度は §2 の表 (標準 1.8 m/s は
  モデリング上の上限としての global cap)。EV は待ち/乗車分離
  (L の待ち 0、乗車 5+2×階差; U の待ち上限 90秒)。エスカレーターは
  length 連動式。黄リンクは min/max でモデルにクランプ。赤リンクは
  L=0、U は駅内最大の2倍。
- **解釈注記 (ANNOTATIONS.md) の反映**: I-1 (§11.1 が §6 を置換)、
  I-2 (改札ペナルティは L/U に加算しない)、I-4 (stair_count 欠落時は
  length/速度の幾何的下限で代用)。
- **4状態分類** (§4): δ_round は stop_times の秒粒度から機械判定
  (秒が :00 の割合 ≥ 99% で分粒度 = 60秒)、δ_door = 30秒。
- **第1軸** (§1, §5): M_pair (Source A = transfers.txt) があるペアだけが
  主張母集団 C に入る。都営は transfers.txt が無いため C は空になり、
  全ペアが Tier 2 台帳 (NO_COMPARISON_VALUE) に入る — これは仕様通り。
  あわせて閾値スイープ {0,60,120,180,300秒} を感度表示として出力する。
- **第2軸** (§11): EV 連結コンポーネントを1つずつ除去し、段差なし
  グラフで経路が消滅する接続を数える (位相的断絶が主指標、定数非依存)。
  副指標として L 側超過も出す。
- **感度パッチ** (§6): 不確実性ソース (walk_speed / stair_model /
  escalator / ev_wait / ev_ride / operator_value / red_placeholder)
  ごとに leave-one-attribute-out で帯域の端点を再計算し、BAND から
  PASS/FAIL へ移る接続数を数える。

## 再現テスト (tests/repro_toei.py)

都営フィード (2026-12-08 ビルド、2026-12-14 月曜ダイヤ) で、凍結前に
実測した次の値をエンジンが再現することを確認する:

- 都庁前の分岐乗換の断絶 = 821件/日、かつ分岐乗換の全数 821件 (100%)
- 都庁前の方向反転ペアの断絶 = 824件/日
- 都営の標準プロファイル認定不成立 (閾値120秒スイープ) = 0件
- 六本木の断絶は全件が方向反転ペア

2026-12-13 実行: **全項目 PASS**。

## 未確定の仮定 (プロトコル v1.1 での明確化事項)

- stair_count のみが存在し length が無い階段リンクの U 側: 秒/段の
  遅側定数がプロトコル表に無いため、L の 1.4 倍とする仮定を置いた
  (graph.py の STAIR_U_FACTOR)。都営フィードでは発動しない
  (stair_count 列自体が無いため I-4 の幾何代用が効く)。
- 感度パッチの粒度: JR フィードの欠損分布 (A9) が判明するまでは
  ソース単位で計算している。列単位の一様欠損が確認されれば属性列
  レベルに切り替える (§6)。
