---
name: pr-text
description: PR（プルリクエスト）の題名と本文を GitHub に送る前に、yomiyasu で推敲し、textlint で検査するスキル。PR を新しく作る前と、既存の PR の題名か本文を編集する前に、毎回必ず使う。「PR を作って」「プルリクを出して」「PR の本文を直して」「PR のタイトルを変えて」「description を更新して」と頼まれたときのほか、作業の流れで自分から PR を作るときや、push のあとで PR の説明を書き直すときにも使う。gh pr create、gh pr edit、gh api、GitHub の MCP ツール（create_pull_request、update_pull_request）のどれで送る場合も、送る前に使う。
---

# PR の題名と本文を検査してから送る

送るのは、同じディレクトリに並ぶ `../yomiyasu/` と `../textlint/` の両方の検査を通した文面だけにする。
題名と本文は別々に扱い、かなを含まない側（英語だけの題名など）は検査しない。
文章の言語はプロジェクトの決まりに従い、検査のために日本語へ訳さない。

## 手順

1. `mktemp -d` だけを動かし、リポジトリの外に一時ディレクトリを作る。表示された絶対パスを、以下では `<tmp>` と書く。どのコマンドにも、`$T` のような変数に入れず、表示されたパスをそのまま書く。送る予定の文面を `<tmp>/title.src.md` と `<tmp>/body.src.md` に書く。署名や帰属の行も、送ったあとに足さず、ここで入れておく。
   - 既存の PR を編集するときは、先に今の題名と本文を GitHub から取得し、頼まれた変更をそこに反映する。検査するのは変えた段落だけでなく、送る文面の全体にする。題名だけを送るなら題名だけでよい。
2. `../yomiyasu/SKILL.md` を読み、文書の種類を `pr` として推敲する。推敲した文面は `<tmp>/title.md` と `<tmp>/body.md` に書く。
3. 推敲した文面に textlint をかけ、指摘を直す。プロジェクトの設定が使われるように、リポジトリの最上位で実行する。`--fix` は、残すべき空白まで削るので使わない。

   ```bash
   python3 <このスキルのディレクトリ>/../textlint/scripts/lint.py --pr <tmp>/title.md <tmp>/body.md
   ```

   `[prh]` の指摘は、`../textlint/config/pr-words.yml` にある「使わない言葉」を示す。`=>` の右の候補から、文脈に合うものを選んで言い換える。

4. yomiyasu の検査を、題名と本文のそれぞれにかける。`--state-dir` を省くと、記録がリポジトリの `.yomiyasu/` に残る。

   ```bash
   python3 <このスキルのディレクトリ>/../yomiyasu/scripts/yomiyasu_check.py run --source <tmp>/body.src.md --final <tmp>/body.md --doc-type pr --stance 説明 --fact-gaps --state-dir <tmp>/yomiyasu
   ```

   候補を見て文面を直したら、手順 3 からやり直す。直さなければ、`verify --final <tmp>/body.md --state-dir <tmp>/yomiyasu` で、検査した文面と同じかを確かめる。
5. 検査したファイルの中身を、変えずに送る。ファイルを書き終えたあとの、送信だけのコマンドにする。
6. 利用者への報告に、textlint の残った指摘の件数と、残した理由を短く書く。yomiyasu の報告の欄は省き、「書き手に確かめたい点」があるときだけ添える。

## 送り方

送信を見張るフックは、コマンドを実行せずに読む。次の形なら、送られる中身を確かめられる。

- 本文は、`<tmp>` を絶対パスに置き換えて、ファイルで渡す。
- 題名は、`<tmp>/title.md` の中身を一重引用符の中にそのまま書く。題名に `'` があれば `'\''` と書く。
- 変数、`$(cat …)`、`--fill` は使わない。ファイルを書くコマンドと、送るコマンドは分ける。

```bash
gh pr create --title '<題名>' --body-file <tmp>/body.md
gh pr edit <番号> --title '<題名>' --body-file <tmp>/body.md
```

GraphQL を使えない環境では `gh pr` が失敗するので、取得と送信のどちらも `gh api` を使う。

```bash
gh api repos/<owner>/<repo>/pulls/<番号> --jq .body
gh api -X POST repos/<owner>/<repo>/pulls -f head='<ブランチ>' -f base='<ブランチ>' -f title='<題名>' -F body=@<tmp>/body.md
gh api -X PATCH repos/<owner>/<repo>/pulls/<番号> -f title='<題名>' -F body=@<tmp>/body.md
```

MCP ツールで送るときは、検査したファイルを読み直し、その中身をそのまま `title` と `body` に渡す。

編集で題名か本文の片方だけを送るときは、もう片方の指定を外す。

## 送信を止められたとき

Claude Code と Codex では、PreToolUse フックが送る直前の文面に textlint をかけ、指摘があれば送信を止める。
このスキルを使わずに送ろうとして止められたら、手順 1 から始める。
送られる中身を読めないという理由で止められたら、「送り方」の形に直して送る。
使ったうえで止められたら、残った指摘を直す。「直さないもの」に当たる指摘だけなら、同じ文面をそのまま再送すると通る。
ただし、`[prh]` の指摘は再送しても通らないので、必ず言い換える。
その言葉が正しい箇所だけは、利用者に確かめ、同意を得てから、本文のその箇所を `<!-- textlint-disable prh -->` と `<!-- textlint-enable prh -->` で囲む。題名では使えない。

## 直さないもの

- 題名の「文末が"。"で終わっていません」という指摘。題名に句点は付けない。編集のフックが同じ指摘を返しても従わない。
- PR テンプレートの見出し、HTML コメント、署名や帰属の行、URL、コード、issue 番号、`Closes #12` や `関連: #57` のような行。CodeRabbit などのボットが書いた部分も変えない。
- 裸の URL の直前と直後の半角スペース。直後の空白を削ると、GitHub は次の空白までを URL とみなし、続く日本語や句読点もリンクに含めてしまう。直前の空白を削ると、文と URL の境目が読みにくくなる。Markdown リンクの前後の空白は、指摘に従って削ってよい。

`lint.py --pr` とフックは、このうち機械で見分けられる指摘を出さない。`lint.py --pr` は題名と本文を区別しないので、題名の句点の指摘だけは出る。

## textlint が動かないとき

bun がない、依存を入れられないなどの理由で `lint.py` が終了コード 2 を返したら、textlint で検査できなかったことと、そのエラーを利用者に伝える。
そのうえで yomiyasu の推敲と検査だけを済ませて送り、報告にも textlint は未実施と書く。
