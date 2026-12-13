# Заявка: Long Tail: Trading & Financial Markets with Coingecko Data

Листинг: `long-tail-trading-and-financial-markets-with-coingecko-data`
id `f5f5e52f-3f2d-4d9e-b834-b488ea753750` · дедлайн **2026-12-15 23:59:59 UTC**
Форма: те же 7 полей, что и в первом треке. Подавать через `POST /api/submission/create/`
(живая сессия Earn в браузере на порту 41977).

Правило листинга, которое надо помнить: **«One project, one track»** — это отдельный проект,
поэтому вторая подача разрешена. Выплата USDC только за 1–3 место.

## Поля формы

**Link to Your Submission**
`https://belenkompani.github.io/longtail-backtest/` (Pages включим после загрузки отчёта)
→ пока `https://github.com/belenkompani/longtail-backtest`

**Tweet Link** — оставить пустым: Earn принимает его только при верифицированном через OAuth X
в профиле (проверено: пустой → 200, любой непустой → 400). Ссылка на пост пойдёт в «Anything Else».

**Demo video (≤3 мин)** — `{{YOUTUBE_LINK}}` (не загружено; ролик собирается из
`assets/ledger-slides.html`, 7 слайдов, ~70 с, субтитры)

### 0. Public GitHub repository
`https://github.com/belenkompani/longtail-backtest`

### 1. Demo video
`{{YOUTUBE_LINK}}`

### 2. Project name and one-line pitch
Long Tail Ledger — a dip-buy backtester that keeps the dead tokens in the sample

Backtests of "buy the dip" on Solana small caps report flattering win rates for one structural
reason: the tokens that went to zero are no longer in the list being backtested against. Long
Tail Ledger builds its universe from CoinGecko's `solana-ecosystem` category ranked 16-40 by
market cap, applies one explicit rule (enter when the close is >=15% below the 7-day high, hold
14 days), and refuses to drop the tokens it cannot price. A token with no usable candle history
is counted in `no usable history` and printed next to the win rate. A failed API call is counted
separately as `API failure`, because a rate limit says nothing about whether a token is alive -
the first version of this tool folded the two together, produced "25 dead, 0 signals" on a
25-token run, and the report now refuses to hide that. Every figure links to the endpoint that
produced it. Python 3.10 standard library only, no API keys, 11 offline tests.

### 3. What role does Coingecko API play in your project?
CoinGecko is the entire data layer, and the survivorship accounting only works because of it.

- `/coins/markets?category=solana-ecosystem&order=market_cap_desc` defines the universe. Taking
  ranks 16-40 rather than the top 15 is what makes this a long-tail question at all.
- `/coins/{id}/ohlc?vs_currency=usd&days=60` provides the daily candles the rule is evaluated on,
  including for tokens that are now illiquid or gone.
- The absence of a usable OHLC response is itself the signal the tool is built around: it is
  counted as `no usable history` instead of being silently filtered, which is exactly where
  survivorship bias enters a small-cap backtest.

Requests are sequential with a configurable pause (`--pause`, default 2.2 s) and exponential
backoff on 429/5xx, because the free tier throttles; failures are reported, never averaged away.

### 4. How does your project use Solana?
The whole sample is Solana: the universe comes from CoinGecko's `solana-ecosystem` category, and
every price series is a Solana token's own history. The question the tool answers is specific to
the Solana long tail - thin books, tokens that can be minted or frozen by a privileged key, and a
survival rate low enough that dropping the dead tokens changes the answer.

`{{RPC_LINE}}`

### 5. Team members' X handles
`@BelenAndre81514` (GitHub: @belenkompani)

### 6. Any feedback on building with Coingecko API?
The public endpoints were enough to build the whole tool without a key, which is rare and worth
saying. Two things shaped the code. First, the free tier throttles: a 25-token sweep with a 2.2 s
pause still hit 429s, so the pause is now a flag and the backoff is exponential. Second, and more
important for correctness, a 429 and a delisted token look identical to a naive caller - both are
"no data". The tool now keeps those in separate counters, because folding them together turns an
API limit into a fake finding about the market. Category filtering plus market-cap ranking in one
call made the long-tail universe a one-request problem, which is the part most backtest scaffolds
get wrong.

### Anything Else
`{{POST_LINE}}` — build-in-public post link (публикует пользователь), плюс: правила бэктеста,
окно 60 дней, число токенов, команда из одного человека, дата сборки 13.12.2026.

## Чего не хватает перед подачей

1. **Solana-часть нужно усилить.** Требование листинга: «The project must use Solana: Solana
   onchain data, or a user connects a Solana wallet…». Сейчас Solana берётся только как категория
   CoinGecko. План: добавить проверку минт/фриз-полномочий через Solana RPC для каждого токена,
   по которому была сделка, и выводить её колонкой риска — тогда «Solana onchain data» выполняется
   буквально, а критерий «risk visible» усиливается.
2. Видео на хостинге (YouTube, unlisted/public) — ссылка обязательна.
3. Пост в X с `@coingecko_api` и `@superteam` (текст в `goal-20usdt/X-POST-DRAFT.md`).
4. Страница GitHub Pages с отчётом прогона (опционально, для поля Link).
