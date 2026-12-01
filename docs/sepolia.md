# Розгортання ColdChain у Sepolia

Локально перевірено порядок `BatchRegistry → ShipmentEscrow → TelemetryRegistry → configureEscrow → configureTelemetry`, початкові ролі, чотири зворотні посилання, відповідність відправника і constructor calldata квитанціям, відновлення після збою до broadcast та продовження за часовими вікнами. Sepolia використовує chain ID `11155111`; в актуальному середовищі RPC, ключі акаунтів і ключ Etherscan відсутні. Фактичних транзакцій Sepolia ще немає.

## 1. Налаштування

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

| Змінна | Що вписати й де отримати |
|---|---|
| `SEPOLIA_RPC_URL` | HTTPS endpoint Ethereum Sepolia. Наприклад, створіть app в Alchemy Dashboard, оберіть Ethereum Sepolia й скопіюйте URL із вкладки endpoint. [Документація Alchemy](https://www.alchemy.com/docs/create-an-api-key) |
| `ETHERSCAN_API_KEY` | Увійдіть у Etherscan, відкрийте API Dashboard, натисніть Add і збережіть ключ. Hardhat використовує один ключ Etherscan V2. [Документація Etherscan](https://docs.etherscan.io/set-up-your-api-key) |
| `ADMIN_PRIVATE_KEY`, `SUPPLIER_PRIVATE_KEY`, `ORACLE_PRIVATE_KEY`, `BUYER_PRIVATE_KEY`, `CARRIER_PRIVATE_KEY` | П’ять окремих тестових акаунтів із вашого гаманця. Внесіть ключі локально в `.env`. Публічні адреси цих акаунтів можна побачити в гаманці або через preflight. |
| `ARBITER_ADDRESS` або `ARBITER_PRIVATE_KEY` | Окремий тестовий акаунт арбітра. Для звичайного сценарію вистачає публічної адреси. Для `challenge` або `forecast_conflict` з активним рішенням арбітра потрібен його ключ. |

Для окремого deploy адміністратор може вказати `SUPPLIER_ADDRESS`, `ARBITER_ADDRESS` й `ORACLE_ADDRESS` і залишити технічні ключі в інших операторів. Повний demo runner потребує підписників із таблиці. Якщо вказані і ключ, і адреса ролі, скрипт звіряє їх. Мережу визначає `--network sepolia`; ручні `*_REGISTRY_ADDRESS` або `SHIPMENT_ESCROW_ADDRESS` для цих команд не потрібні. Робочі адреси читаються з маніфесту.

## 2. Поповнення

Поповніть публічні адреси **admin** для розгортання, конфігурації та моделі, **supplier** для реєстрації, дозволу й custody, **oracle** для 24 пакетів, прогнозу й доказу, **buyer** для депозиту та транзакцій, **carrier** для custody, доставки й withdraw. Для активного арбітражу поповніть також **arbiter**. У типовому сценарії депозит покупця дорівнює 1001 wei. За потреби суму вибирають один раз через `seed --fee <wei>`. Додайте запас на gas за оцінкою гаманця й RPC. У faucet вводьте лише публічну адресу, використовуючи мережу Ethereum Sepolia. [Перелік faucet Ethereum](https://ethereum.org/developers/docs/networks/#sepolia) · [Alchemy Sepolia Faucet](https://www.alchemy.com/faucets/ethereum-sepolia)

## 3. Команди й очікуваний результат

| Крок | Команда у PowerShell | Що очікувати |
|---|---|---|
| 1 | `npm.cmd ci` | Встановлені версії з `package-lock.json`. |
| 2 | `npm.cmd run compile` | Артефакти Solidity 0.8.28 для трьох контрактів. |
| 3 | `npm.cmd run sepolia:check` | `chainId: 11155111`, публічні адреси, `balanceWei` і прапорці наявності підписників та ключа Etherscan. `normal_demo_configured` означає наявність налаштувань і ненульові потрібні баланси. Це не оцінка достатності газу й не перевірка дійсності ключа Etherscan. |
| 4 | `npm.cmd run deploy -- --network sepolia` | `deployed` і `shared/deployments/11155111.json` з адресами, constructor args, блоками й хешами п’яти транзакцій. Якщо бачите `waiting_for_receipt`, повторіть саме цю команду. |
| 5 | `npm.cmd run verify-sepolia -- --network sepolia` | Верифіковано або вже верифіковано кожну з трьох адрес. Якщо оглядач ще індексує контракти, повторіть після появи deployment receipts. Звірте вкладку Contract у [Sepolia Etherscan](https://sepolia.etherscan.io/). |
| 6 | `npm.cmd run seed -- --network sepolia --mode normal --run lr2` | `confirmed`, ID угоди у Funded і шлях журналу. Покупець вніс депозит. Запустіть наступний крок до `startBy`. |
| 7 | `npm.cmd run scenario -- --network sepolia --mode normal --run lr2` | Передача перевізнику й старт. Далі `waiting_for_window` із `packetSeq` і Unix-часом `until`, поки не готове потрібне годинне вікно. Повторіть команду з тим самим `--run lr2`. |
| 8 | Та сама команда від 12 повних годин після старту й до завершення 24-ї, потім після завершення 24-ї | У першому прогоні накопичені пакети й `forecastStatus: confirmed`. У наступному — решта пакетів, доказ, доставка, передача покупцеві, Proposed та `waiting_for_window` з `step: finalize`. |
| 9 | Та сама команда після `until` для finalize | `confirmed`, `Settled`, розподіл `buyerCredit: 0`, `carrierCredit: 1001` для типової суми, доступний залишок після withdraw дорівнює нулю. |
| 10 | `npm.cmd run verify-integrity -- --network sepolia --mode normal --run lr2` | `INTEGRITY_OK`, хеш доказу, root і `packets: 24`. |

Перші 12 пакетів можна подати разом після **12 повних годин**. Плануйте запас до 24-ї години для включення транзакцій прогнозу, а фіналізація відбувається через 24 години після пропозиції розрахунку. Для перетворення `until` використайте `[DateTimeOffset]::FromUnixTimeSeconds(<until>).ToLocalTime()`.

## Відновлення

Збережіть `.coldchain/`, маніфест і той самий `--run`. Підписану транзакцію для повторного надсилання збережено локально перед broadcast, а хеш записано в журнал. Повторний запуск звіряє квитанцію і може подати той самий підписаний виклик повторно. `waiting_for_receipt` містить хеш для перевірки в оглядачі. Якщо транзакцію замінено іншим викликом, мережа зазнала реорганізації або змінилися артефакти частково завершеного deploy, звірте вже підтверджені адреси й квитанції перед продовженням. Для нового розгортання використайте інший `--manifest`. Скрипт зберігає початковий контрактний розклад і читає час Sepolia з останнього блока.
