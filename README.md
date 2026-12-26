# ai-gateway

Headless execution gateway that lets kobito and other automation clients run
Claude on the Mac over Tailscale SSH, with run monitoring and usage reporting.

## kobito実行の中継

人間向けのWebチャットと会話の保存は2026-11-01に撤去した（FEZ-266）。人間はClaude/Codexそれぞれの公式アプリを使う。Macのローカル環境をスマホから使う場合はClaude Remote Controlを使う。

### Project別kobitoの実行（opt-in）

`POST /api/run`は`project_id`・`repo`・`execution_mode`（`work`）を受け取れる。指定したProjectとrepoの対応、稼働設定はMacのkobito側`project_slack.py exec`が私有設定で検証し、異なるrepoへの実行を拒否する。

Slackの即時会話は、2026-11からMacのkobito受付が直接実行する（FEZ-281）。このサービスは`source: "kobito-slack"`と`conversation`モードを400で拒否する。

`KOBITO_PROJECT_DISPATCH_ENABLED`（既定false）がtrueの場合、従来のkobito定期実行で登録Projectを順番に選ぶ。`KOBITO_PROJECT_RUNNER`はMac側のrunnerパス（既定`~/repos/kobito/scripts/project_slack.py`）。選択に失敗したり稼働Projectがない場合は、従来の全Project横断実行へ戻らず終了する。新しいSchedulerやクラウドサービスを追加しない。秘密情報とProject・channel対応表はMac側で管理し、コンテナイメージへ含めない。

この機能はhuman-agent-boardのProject対応とkobitoのSlack受付実装を先に反映してから有効にする。導入・本人照合・置き手紙・承認の検証はkobitoの`SLACK_SETUP.md`を参照する。
既存の`cloudbuild.yaml`も`_KOBITO_PROJECT_DISPATCH_ENABLED: "false"`を既定とする。稼働を切り替える際は既存トリガーの同名substitutionで指定し、別のトリガーやSchedulerを作らない。

### Web authentication configuration

Authentication and execution backends are controlled by environment
variables. `AUTH_MODE=shared_token` preserves the original bearer-token flow.
`AUTH_MODE=oauth` enables Google and/or LINE Login; a provider is shown only
when both its ID and secret are configured.

| Variable | Values / purpose |
| --- | --- |
| `AUTH_MODE` | `shared_token` or `oauth` |
| `ACCESS_MODE` | `private` (allowlist) or `authenticated` (any signed-in account) |
| `AUTHORIZED_GOOGLE_EMAILS` | Comma-separated verified emails for private mode |
| `AUTHORIZED_LINE_USER_IDS` | Comma-separated LINE Login user IDs for private mode |
| `LIFF_ID` | LIFF app ID used by `/usage.html`; empty disables LIFF |
| `EXECUTION_ENABLED` | Global execution kill switch |
| `CLAUDE_ENABLED` | Enable the currently implemented Claude executor |
| `CODEX_ENABLED` | Allow kobito runs to use Codex when the Mac selects it (FEZ-143) |
| `USAGE_PRIVATE_ONLY` | Keep `/api/usage` restricted to allowlisted identities |

OAuth secrets belong in Secret Manager (`SESSION_SECRET`,
`GOOGLE_OAUTH_CLIENT_SECRET`, and `LINE_LOGIN_CHANNEL_SECRET`). IDs and access
policy are Cloud Build trigger substitutions. Configure these callback URLs:

- Google: `https://<service-host>/auth/callback/google`
- LINE Login: `https://<service-host>/auth/callback/line`

The usage dashboard can reuse that same LINE Login channel through a LIFF app.
Set its Endpoint URL to `https://<service-host>/usage.html`, request only
`openid` and `profile`, and put its public LIFF ID in `LIFF_ID`. The browser
sends the LIFF ID token to `/auth/liff`; the server verifies it directly with
LINE before creating the same application session used by ordinary LINE Login.

Google uses the OpenID Connect authorization-code flow with a verified email.
LINE Login uses OpenID Connect with server-side ID-token verification. Both
flows validate `state` and `nonce`; the resulting application session is kept
in a Secure, HttpOnly, SameSite=Lax signed cookie for 30 days.

## Execution environment

kobitoの実行はMac（Tailscale経由のSSH）だけで行う。Macが止まっている間の代わりの実行環境（GCP VMフォールバック）は、2026-11-01に不要と判断して撤去した（FEZ-266）。

### Tailscale authentication

コンテナは起動のたびに、環境変数 `TAILSCALE_AUTHKEY`（Secret Managerの値）でtailnetに参加する（`scripts/start.sh`）。この値には2種類使える。

| 値 | 先頭 | 期限 | 備考 |
|---|---|---|---|
| 認証キー | `tskey-auth-` | 最長90日 | 切れると起動できなくなる（更新が必要） |
| OAuthクライアントのシークレット | `tskey-client-` | 認証キーの90日制限は受けない | 起動のたびにTailscaleが短命の認証キーを作るので、更新作業が要らない（推奨） |

OAuthクライアントのシークレットを使うときは、次を用意する。

1. tailnetのポリシーファイルの `tagOwners` に、使うタグ（既定は `tag:ai-gateway`）を追加する。
2. ポリシーファイルのACLで、そのタグのノードからSSH先（Mac）への接続を許可する。タグ付きのノードはユーザー所有のノードとは別に扱われる。
3. 管理画面（Settings → OAuth clients）で、スコープ `auth_keys`（Write）とそのタグを持つOAuthクライアントを作り、表示されたシークレット（一度しか表示されない）を `TAILSCALE_AUTHKEY` に入れる。

`tskey-client-` で始まる値のときだけ、スクリプトは `?ephemeral=true&preauthorized=true` を付け、`--advertise-tags` を渡す。タグは環境変数 `TAILSCALE_TAGS`（カンマ区切り）で変えられる。ノード名は `TAILSCALE_HOSTNAME`（既定 `ai-gateway-cloudrun`）。登録されたノードは ephemeral なので、停止すると管理画面から消える。

値を入れ替えるには、Secretに新しいバージョンを追加する。`latest` を参照しているので、再デプロイは要らず、次のインスタンスの起動から使われる。認証キーが期限切れ・無効のときの症状は、起動ログの `invalid key`、Cloud Runの起動失敗、`/api/run` の503。

OAuthクライアントのシークレットは無期限とは限らない。有効期限や取り消し・ローテーションの方法は、Tailscaleの [OAuth clients](https://tailscale.com/docs/features/oauth-clients) で確認する。

## Board通知

Board・kobitoの通知と承認はSlackに一本化した。LINE Messaging APIのwebhook（`/line/webhook`）、リッチメニュー、「kobito状況」の問い合わせは2026-11に撤去した（FEZ-273）。LINE Login（usage画面のログイン）は引き続き使う。

### kobito実行監視

`/api/run`がkobitoの固定プロンプトまたは`source: "kobito"`を受け取ると、Mac上のhuman-agent-boardへ実行開始、60秒heartbeat、正常・異常終了を自動記録する。gateway/SSHエラーでは同一障害を重複させず、ユーザー対応依頼をBoard（通知はSlack）へ送る。正常終了時にその障害項目を自動解消する。

kobitoの実行に使うagent（Claude Code / Codex）は、実行のたびにMacの`project_slack.py agent`（`~/.config/kobito/projects.json`の`agent`）で決まる。切り替えにデプロイは要らない。決まったagentはその実行の最後まで固定し、失敗しても、もう一方のagentでは実行しない。選択を読めないとき、またはCodexが選ばれたのに`CODEX_ENABLED`がfalseのときは、503を返して何も始めない。Boardの実行記録のtriggerは`cloud-scheduler/<agent>`、SSEの最初のイベントは`agent_selected`。CodexはMacの`codex_bin`で`codex exec --json -s danger-full-access -c approval_policy="never"`として実行する。

`POST /api/kobito-health`は、heartbeatが15分以上停止した実行、21時間以上起動が確認できない状態、連続失敗を検査する。別のCloud Schedulerから1日1回（22時）呼び出すことで、通常のkobitoトリガー自体が止まった場合も検知できる。21時間は、kobitoが2〜7時台だけ動く前提で「前夜に一度も動いていない」を表す。実行時間帯か検知の時刻を変えるときは、この値（`src/routes/run_task.py`の`_MISSING_AFTER_SECONDS`）も見直す。認証は他の`/api/*`と同じBearer tokenを使う。異常（stale・missing・degraded）やMacに接続できないときは、このサービスから直接SlackのDM（`SLACK_BOT_TOKEN`のボット、宛先は`SLACK_ALERT_USER_ID`）で通知する。Macが止まっていても届くようにするため、Mac側の受付を経由しない（FEZ-282）。Boardには記録だけを残し、Board経由の通知はしない。

### ai-gateway自体の停止検知

`/api/kobito-health`はai-gatewayの中で動くので、コンテナが起動できないとき（Tailscaleの認証切れなど）は通知も出ない。これを外から検知するため、Cloud Monitoringのログベースのアラートを使う。名前が`kobito-`で始まるCloud Schedulerジョブが失敗すると通知し、失敗が続いている間は1日1回だけ知らせる。条件は`monitoring/kobito-scheduler-failure.json`にある。

Macに届かないだけのときも、ジョブは503で失敗するので通知される。`/api/kobito-health`のDMと重なることがあるが、片方の経路が壊れていても届くように、除外していない。ジョブが1つも起動しない場合（Schedulerの一時停止など）は検知できない。

デプロイには含まれないので、プロジェクトごとに一度だけ登録する。通知先は個人情報なので、リポジトリには書かない。

```bash
gcloud beta monitoring channels create --project=PROJECT_ID \
  --display-name="kobito alerts" --type=email --channel-labels=email_address=YOU@example.com
```

```bash
gcloud monitoring policies create --project=PROJECT_ID \
  --policy-from-file=monitoring/kobito-scheduler-failure.json \
  --notification-channels=CHANNEL_NAME
```

`CHANNEL_NAME`は1つ目のコマンドが表示する`projects/.../notificationChannels/...`。アラートは2026年12月時点では無料。2027-09-01以降に課金が始まる予定なので、[料金](https://cloud.google.com/stackdriver/pricing)を確認する。

監視ジョブを追加する場合も既存の`ai-gateway`・単一リージョンを利用し、Cloud Runのmin instancesやCPU設定は変更しない。
