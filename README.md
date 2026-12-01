# ColdChain

ColdChain фіксує відповідальне зберігання охолодженої партії, хеші телеметрії та розрахунок за перевезення. SQLite зберігає точні байти документів. Локальний оракул відтворює синтетичний CSV із ЛР1 і відправляє оцінки заглушки `stub-v1`. Контракти перевіряють час, права, commitment та порядок записів. Окремий клієнт звіряє агрегати з документами.

## Запуск у PowerShell

Потрібні Node.js 24.12.0, npm і Python 3.12. Для графіка встановіть Matplotlib, для тестів ЛР1 використайте зафіксовані Python-залежності, для аналізу встановіть Slither.

```powershell
npm.cmd ci
npm.cmd run compile
python -m pip install -r requirements.txt
python -m pip install slither-analyzer==0.11.6
npm.cmd test
npm.cmd run test:lr1
npm.cmd run coverage
npm.cmd run security
npm.cmd run shared
npm.cmd run gas
```

В одному терміналі запустіть локальний RPC.

```powershell
npm.cmd run node
```

В іншому розгорніть контракти й пройдіть локальні сценарії. `--fresh` зберігає попередній локальний маніфест під іменем із суфіксом `.previous` і виконує нове розгортання. Під час повторення на тому самому RPC можна продовжити поточний прогін, опустивши цей параметр.

```powershell
npm.cmd run deploy -- --fresh
npm.cmd run seed -- --mode normal
npm.cmd run scenario -- --mode normal
npm.cmd run scenario -- --mode penalty
npm.cmd run scenario -- --mode forecast_conflict
npm.cmd run scenario -- --mode challenge
npm.cmd run scenario -- --mode timeout
npm.cmd run scenario -- --mode cancelled
npm.cmd run scenario -- --mode missing_forecast
npm.cmd run scenario -- --mode low_coverage
npm.cmd run verify-integrity -- --mode penalty
npm.cmd run verify-integrity -- --mode penalty --mutate-byte
```

Позитивна перевірка відтворює всі 24 кроки root і повертає `INTEGRITY_OK`. Друга команда інвертує один біт копії доказу, повертає `INTEGRITY_MISMATCH` і завершується з кодом 1. Для власного підміненого файла передайте `--tampered <path>`. Ручний запуск оракула використовує ті самі контракти й ту саму базу.

```powershell
npm.cmd run scenario -- --mode normal --run manual --start-only
npm.cmd run oracle-stub -- --mode normal --run manual --score-bps 0
npm.cmd run scenario -- --mode normal --run manual
npm.cmd run verify-integrity -- --mode normal --run manual
```

`oracle-stub` також приймає `--id`, `--score-bps`, `--model-hash`, `--features-hash`, `--observed-until` для окремої відправки вже сформованого прогнозу. Канонічний feature manifest має бути у SQLite. `--run` створює окремий журнал і дозволяє розпочати нову угоду того самого типу. `--database` задає шлях SQLite, `--manifest` задає шлях маніфесту мережі. За замовчуванням робочі журнали, база й блокування запису зберігаються в `.coldchain/`.

```powershell
npm.cmd run pause-system
npm.cmd run pause-system -- --unpause
```

Команда керування паузою перевіряє квитанції трьох послідовних транзакцій. `challenge`, `timeout`, `withdraw` і `withdrawTo` залишаються доступними в ескроу. Деталі ролей, винятків і переходів є в [довідці контрактів](docs/contracts.md).

## Sepolia

Кроки, джерела налаштувань, потрібні баланси й очікувані результати наведено в [інструкції Sepolia](docs/sepolia.md). Опубліковані адреси та хеші транзакцій містить [маніфест розгортання](shared/deployments/11155111.json). Для нових записів потрібні налаштовані підписники тестової мережі.

## Матеріали та інтеграція

- [Матеріали до звіту й скріншотів](docs/report-materials.md)
- [Функції, події, помилки та діаграми](docs/contracts.md)
- [Таблиця змін ЛР1 → ЛР2 та уточнення v1](docs/changes.md)
- [Безпека та розбір Slither](docs/security.md)
- [Перевірка оригінального ABI v1.0](docs/abi-compatibility.md)
- [Таблиця вимірювань газу](docs/results/gas-table.md), [CSV](docs/results/gas.csv), [JSON](docs/results/gas.json), [діаграма](docs/results/gas.png)
- [Інтерфейси, ABI, маніфести, формати та fixtures для ЛР3](shared/README.md)

[Оригінальний архів](docs/specification/ColdChain_LR2_Contract_v1/) розпаковано та звірено за контрольними сумами. Команда `npm.cmd run shared -- --abi-only` перевіряє реалізацію за архівом.

## ЛР3 — машинне навчання та вебінтерфейс

Навчальний проєкт для моніторингу холодового ланцюга. Оракул оцінює ризик псування за першими 12 годинами рейсу, фіксує прогноз і формує доказ телеметрії за 24 години.

## Запуск у Docker

Запустіть стек із кореня репозиторію:

```sh
docker compose up --build -d
```

Вебінтерфейс доступний на [localhost:8080](http://localhost:8080), документація API — на [localhost:8080/api/docs](http://localhost:8080/api/docs). На чистому запуску контейнер `model-init` навчить і збереже модель. На сторінці рейсу доступні запуск прогнозу, підготовка звіту, історія й перевірка звіту. Підключення гаманця перевіряє обліковий запис і мережу, а відтворення вимірювань виконує локальний адаптер.

Окремі команди для відтворення навчання, replay і тестів:

```sh
docker compose run --rm --build train
docker compose run --rm --build replay --shipment 1
docker compose run --rm replay --shipment 2 --missing-prefix
docker compose run --rm --entrypoint python replay -m unittest discover -s tests -v
```

`train` зберігає модель, маніфест, метрики й графіки в `artifacts/lr3/`. Команда `replay` запускає локальний сценарій із PostgreSQL і адаптером симуляції ЛР2. Для нового сценарію задайте новий `--shipment`. Інтеграційні тести використовують окрему схему PostgreSQL.

## Карта репозиторію

| Де | Що там |
|---|---|
| `coldchain/shipments/` | Модель перевезення й інтерфейс читання стану та аудиту |
| `coldchain/telemetry/` | Вимірювання, погодинні пакети та кінцевий доказ |
| `coldchain/forecasting/` | Спільна схема ознак, завантаження моделі, окремий пакет навчання |
| `coldchain/oracle/` | Сценарій оракула, відправлення операцій і перевірка доказів |
| `coldchain/adapters/` | PostgreSQL і симуляція ЛР2 |
| `coldchain/cli/` | Локальний запуск сценарію replay |
| `coldchain/api/` | FastAPI, сесії ролей і представлення для вебінтерфейсу |
| `frontend/` | Вебінтерфейс і зворотний проксі до API |
| `ml/` | Ноутбук, відтворення експерименту ЛР1 і [картка моделі ЛР3](ml/MODEL_CARD.md) |
| `docs/lr1/` | [Опис вихідного архіву](docs/lr1/README.md) та проєктні нотатки ЛР1 |
| `tests/` | Регресійні тести доменних правил, ML-релізу й оракула |

Межі модулів та інтеграції описано в [ARCHITECTURE.md](ARCHITECTURE.md).

### Перевірка з контрактами на локальній EVM

Використайте окремий Docker-проєкт для чистого розгортання. Команди нижче відкривають вебінтерфейс на порту 8081, а RPC залишають усередині мережі Docker.

```sh
export COLDCHAIN_PORT=8081
docker compose -p coldchain-lr3 -f compose.yaml -f compose.evm.yaml build evm api frontend
docker compose -p coldchain-lr3 -f compose.yaml -f compose.evm.yaml up -d --wait
docker compose -p coldchain-lr3 -f compose.yaml -f compose.evm.yaml run --rm evm-acceptance
```

Перевірка реєструє навчену модель, створює два рейси, підписує записи оракула, звіряє звіти й проходить розрахунок та виведення тестових коштів. У другому рейсі пропуски блокують прогноз, а контракт передає розрахунок на розгляд. Команда друкує ідентифікатори рейсів, хеші транзакцій і доказів. Фронтенд на [localhost:8081](http://localhost:8081) читає події безпосередньо з RPC. Для нового прогону після перезапуску вузла Hardhat використовуйте нове ім’я Docker-проєкту, щоб уникнути повторного використання стану попереднього розгортання.

Хеші транзакцій контрольного прогону збережено у [результатах приймання](docs/lr3/evm-acceptance.json).

Для наявного розгортання API приймає `RPC_URL` і `COLDCHAIN_DEPLOYMENT_MANIFEST`. Оракул запускається командою `python -m coldchain.cli.oracle_live --shipment ID --metadata FILE` з тими самими параметрами мережі, `DATABASE_URL` та `ORACLE_PRIVATE_KEY`. Він читає умови рейсу і хеш зареєстрованої моделі. До початку прогнозного вікна доступні лише завершені вимірювання. Для публічної мережі реєстрація моделі та створення угоди потребують окремих налаштованих підписників і звичайного перебігу часу.

## Створення й проведення рейсу на сайті

На вкладці **Рейси** натисніть **Створити рейс**, введіть публічні адреси покупця й перевізника та виберіть вимірювання. Вкладка **Керування рейсом** підкаже, який акаунт MetaMask має підписати чергову дію. Рейс з’явиться у списку після підтвердження транзакції покупця. Прогрес форми зберігається в браузері для цієї мережі й адреси сайту.

Послідовність дій на сайті відтворює правила контрактів. Адміністратор реєструє навчену модель один раз, постачальник реєструє партію та дозволяє її перевезення, покупець створює рейс із депозитом у 1001 wei, а перевізник приймає партію та запускає рейс. Далі оракул готує прогноз і звіт. Покупець приймає доставлену партію, проводить розрахунок, а учасники виводять доступні нарахування. У сценарії з пропусками рішення про розподіл приймає арбітр.

### Локальний Hardhat і MetaMask

```sh
export COLDCHAIN_PORT=8082
export COLDCHAIN_RPC_PORT=8545
docker compose -p coldchain-wallet -f compose.yaml -f compose.evm.yaml -f compose.wallet.yaml build evm api frontend
docker compose -p coldchain-wallet -f compose.yaml -f compose.evm.yaml -f compose.wallet.yaml up -d --wait
```

Відкрийте [сайт](http://127.0.0.1:8082). У MetaMask додайте мережу **ColdChain Hardhat** із RPC `http://127.0.0.1:8545`, chain ID `31337` та валютою `ETH`. RPC слухає тільки loopback. Для підпису імпортуйте тестові акаунти Hardhat №0 (адміністратор), №1 (постачальник), №2 (арбітр для сценарію з пропусками), №4 (покупець), №5 (перевізник). Їхні ключі є у стартовому виводі вузла Hardhat. Ці ключі публічно відомі й призначені для локальної мережі. Локальний оракул використовує акаунт №3 без ручного імпорту.

Під час натискання «Підготувати прогноз», «Підготувати звіт» і «Завершити розрахунок» стенд переводить годинник Hardhat до потрібного моменту. Якщо вузол зупинився, для чистого запуску використайте нову назву Docker-проєкту та вільні порти для сайту і RPC.

### Sepolia і MetaMask

```sh
export COLDCHAIN_PORT=8083
docker compose -p coldchain-sepolia -f compose.yaml -f compose.sepolia.yaml up -d --build --wait
```

Відкрийте [сайт](http://127.0.0.1:8083) і виберіть Sepolia в MetaMask. Додайте акаунти покупця, перевізника, постачальника та адміністратора з окремими тестовими ключами й запасом SepoliaETH. Якщо показуєте сценарій із пропусками до розподілу, також потрібен поповнений акаунт арбітра. Сервер отримує `SEPOLIA_RPC_URL` і `ORACLE_PRIVATE_KEY` з локального `.env`. Адреси контрактів беруться з чинного маніфесту. Після підписання сайт дає посилання на транзакцію в Sepolia Etherscan.

У Sepolia вікна не прискорюються. Запустіть рейс завчасно. Прогноз готуйте після 12-ї та до 24-ї години, звіт і доставку — після 24-ї години. Звичайний розрахунок можна завершити після ще 24 годин від пропозиції розрахунку. Для показу всіх етапів за один захист підготуйте публічні рейси на різних етапах.

## ЛР 4 — експерименти й аналіз

План, команди запуску, оцінка нефункціональних вимог, сирі вимірювання та графіки є в [матеріалах ЛР 4](docs/lr4/README.md).
