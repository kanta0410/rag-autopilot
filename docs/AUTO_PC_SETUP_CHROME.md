# AUTO_PC_SETUP_CHROME — 登録の台本(Claude in Chrome で回す)

この台本は、Claude in Chrome(本人の Chrome・本人のログイン)に渡して読ませる手順書です。
Claude は登録ページを開き、入力欄まで進めます。**押す直前で必ず止めて、本人に渡します。**
項目の中身(無料枠・所要分・止める場所)は `src/autopilot/pcsetup/catalog.json` が正。ここはその手順。

## 0. 先に Claude に読ませる決まり(毎回この節ごと貼る)

あなた(Claude)は、本人の Chrome で登録を手伝います。次を守ってください。

1. **打たないもの**: パスワード・API キー・トークン・カード番号・電話番号・確認コード(メール/SMS/認証アプリ)・回復コード。欄があったら止めて、本人に「ここはあなたが入れてください」と言う。
2. **押さないもの**: アカウント作成・送信(Create / Sign up / 登録)・規約やプライバシーへの同意(Agree / Accept / 同意)・支払い・プラン変更(Upgrade / Subscribe / Pay)・電話認証(Verify / Send code)・他サービスへの許可(Authorize / 許可)・キーやトークンの作成(Create key / Generate token)・パズル(本人確認)。
3. **打ってよいもの**: この会話で本人が言った「名前」「メールアドレス」「ユーザー名の案」だけ。推測で作らない。分からなければ聞く。
4. **キーが出る画面は見ない**: キーやトークンが表示される画面に入ったら、スクリーンショットもページの読み取りもしない。本人が「閉じた」と言うまで待つ。
5. **止め方**: 「ここで止めます。〈ボタン名〉を押すのは、あなたです。終わったら『次』と言ってください。」と1行で言う。
6. **既にあるなら作らない**: 本人がもう持っているアカウントは、作らずにログインだけ本人に頼み、次へ進む。
7. **記録**: 進み具合は、項目の id と「済/飛ばす/止まった」だけをチャットに書く。メール・名前・キーは書かない。
8. **買わない**: 有料プランの選択は本人が決める。Claude は値段を見せるだけ。

## 1. 準備(人がやる・Claude in Chrome より前)

| 順 | やること | 誰 | 分 |
|---|---|---|---|
| 1 | Chrome を開き、本人の Google アカウントでサインイン(`google_account`) | 本人 | 3 |
| 2 | `claude_account`: claude.ai に本人のメールで登録 → Pro 以上を本人が選んで支払う | 本人(横で案内) | 10 |
| 3 | Claude in Chrome の拡張を入れ、本人の Claude でログイン | 本人 | 3 |
| 4 | パスワードの保存先を決める(Chrome のパスワード マネージャーで足りる) | 本人 | 2 |

Claude in Chrome は本人の Claude(有料プラン)で動くため、`claude_account` だけはこの台本の外で、先に本人が済ませます。
案内する人(サポート役)の Claude アカウントを、相手の Chrome に入れない。

### 1-1. URL の確かめ(2026-12-11〔実測〕)

- この台本の 13 個の URL は全部つながった(curl で 200/202。ログインの要るページはログイン画面へ飛ぶ)。
- Notion の `https://www.notion.so/signup` は `https://app.notion.com/signup` に飛ぶ(どちらで開いてもよい)。
- **GitHub はブラウザでない取得や自動ブラウザ(Playwright など)を 403 で断る。** 台本は本物の Chrome で Claude in Chrome に回させる。自動ブラウザで代えない。パズル(本人確認)が出たら本人が解く。
- **ログイン済みの Chrome では登録ページが自分の画面へ飛ぶ**(GitHub → ダッシュボード、HF → welcome)。登録は、本人用の新しい Chrome のプロフィールで、サポート役のログインが無い状態で始める。

## 2. 台本(この順に回す)

各節は「開く → 進める → 止める → 本人の後」の4行。`止める` で必ず止まる。

### `authenticator` スマホの認証アプリ(Chrome ではない)
- 開く: なし。本人のスマホで Google Authenticator か Microsoft Authenticator を入れてもらう。
- 進める: なし(Claude は何もしない)。
- **止める**: 全部本人。
- 本人の後: GitHub の2段階認証で使う。回復コードは本人が保存。

### `github_account` GitHub
- 開く: https://github.com/signup
- 進める: メール欄に、本人が言ったメールを入れる。
- **止める**: パスワード・ユーザー名の確定・パズル・「Create account」・メールの確認コード。
- 本人の後: 2段階認証の設定(Settings → Password and authentication)は本人。Claude は場所を開くだけ。
- その後(PC で): `gh auth login`(`gh_login`)。ブラウザに出る8桁のコードと「Authorize」は本人。

### `gemini_api` Google AI Studio(Gemini API キー)
- 開く: https://aistudio.google.com/apikey
- 進める: Google のサインインが済んでいるか見るだけ。
- **止める**: 規約の同意・「API キーを作成」。キーが出たら、Claude は画面を見ない。
- 本人の後: 本人が PC で `scripts\pc_ai_env.ps1 -Name GEMINI_API_KEY` を開き、貼り付ける(画面に出ない)。
- 伝えること: 無料枠の入力は Google の改善に使われることがある。社外秘は入れない〔要確認〕。

### `huggingface` Hugging Face(トークン)
- 開く: https://huggingface.co/join
- 進める: メール欄に、本人が言ったメールを入れる。
- **止める**: パスワード・「Next」以降の送信・メールの確認・ユーザー名の確定。
- 本人の後: https://huggingface.co/settings/tokens を開く。種類は Read。**止める**: 「Create token」と、出たトークン(Claude は見ない)。
- 本人が `scripts\pc_ai_env.ps1 -Name HF_TOKEN` で入れる。

### `vercel` Vercel(GitHub でログイン)
- 開く: https://vercel.com/signup
- 進める: プランの説明(Hobby=個人の非商用・Pro=仕事)を本人に読み上げる。「Continue with GitHub」を指す。
- **止める**: 「Continue with GitHub」そのもの(2026-12-11〔実測〕: 登録ページにプランの選択は無く、続けると規約に同意したことになる)・その後の GitHub の「Authorize」。
- 伝えること: 会社の仕事で公開するなら Hobby の条件に合わない〔要確認〕。決めるのは本人。

### `kaggle` Kaggle(電話認証で無料 GPU)
- 開く: https://www.kaggle.com/account/login?phase=startRegisterTab
- 進める: 「Register with Google」と「Register with Email」を指す(2026-12-11〔実測〕: 先にクッキーの帯「OK, Got it」が出る。押すのは本人)。
- **止める**: 「Register with Google」(Google のアカウントの情報を使う許可になる)・規約の同意・ユーザー名の確定。
- 本人の後: https://www.kaggle.com/settings を開き、Phone verification の場所を見せる。**止める**: 電話番号・確認コード(本人)。
- API を使うなら、同じ設定画面の API の欄で本人がトークンを作る(Claude は見ない)。

### `colab` Google Colab
- 開く: https://colab.research.google.com/
- 進める: 「ノートブックを新規作成」まで(無料・登録なし)。
- **止める**: 有料プランの画面には進まない。Google の許可は本人。
- 本人の後: `print("hello")` を1つ動かして見せる。

### `miro` Miro(Developer・API トークン)
- 開く: https://miro.com/signup/
- 進める: メール欄に、本人が言ったメールを入れる。
- **止める**: 「キャンバスを開く」(2026-12-11〔実測〕: パスワードは無く、ログインのリンクがメールで届く。押すと規約に同意したことになる)・メールのリンク。
- 本人の後: https://developers.miro.com/ を開き、「Build an app」→ Developer チームの作成画面まで。**止める**: チームの作成・アプリの作成・「Install app and get OAuth token」(トークンは本人。Claude は見ない)。
- 本人が `scripts\pc_ai_env.ps1 -Name MIRO_ACCESS_TOKEN` で入れる。

### `openai_api` OpenAI API(任意)
- 開く: https://platform.openai.com/signup
- 進める: メール欄に、本人が言ったメールを入れる。
- **止める**: パスワード・電話の確認・支払い(前払い)・キーの作成。
- 本人の後: 支払いを入れたら、先に使う上限(`spend_limits`)を本人が決める。キーは `pc_ai_env.ps1 -Name OPENAI_API_KEY`。

### `notion` Notion(任意)
- 開く: https://www.notion.so/signup
- 進める: メール欄に、本人が言ったメールを入れる。
- **止める**: メールの確認コード・規約。
- 伝えること: Claude からつなぐなら公式の Notion MCP(ログインだけ)で足りる。トークン(`NOTION_TOKEN`)は要るときに本人が作る。

### `spend_limits` API の使いすぎ防止
- 開く: 有料の API を入れたサービスの上限の画面(例: https://platform.openai.com/settings/organization/limits)。
- 進める: 画面の場所を見せるだけ。
- **止める**: 金額の入力と保存は本人。
- 伝えること: キーより先に上限。無料枠だけのサービスは不要。

## 3. 終わったら

1. PC で `scripts\pc_ai_env.ps1 -List`(ある/無い だけが出る)。
2. `scripts\pc_ai_doctor.ps1` をもう一度(T4)。必須の [無い] が 0 なら合格。
3. Claude in Chrome のタブを閉じる。チャットにキーやメールが残っていないかを本人と見る。
