# Вебінтерфейс ColdChain Monitor

Запуск із кореня репозиторію й перевірки описані в [README ColdChain](../README.md).

- `src/frontend/public/app.js` керує вибором рейсу, навігацією та діями користувача.
- `src/frontend/public/ui/components.js` містить картку показника, індикатор статусу, рядок таблиці та повідомлення. Спільні стилі й токени лежать поруч.
- `src/frontend/public/ui/overview.js` і `src/frontend/public/ui/audit.js` відповідають за свої екрани.
- `src/frontend/public/api.js` працює з FastAPI через локальний проксі, `src/frontend/public/wallet.js` підключає гаманець і перевіряє мережу.

- `src/frontend/public/workflow.js` веде користувача від чернетки до розрахунку й готує дії для підпису гаманцем.
