# Исходники ассистента v3 maksim

В этой папке Python-адаптер Ollama, RAG, поиск преподавателей, MCP, тесты, настройки и Windows-скрипты. Готовая [сборка v3](https://github.com/dragmeout/AIMGTU/releases/tag/v3-maksim) содержит программы, веса, 155 документов и SQLite-индекс. Она запускается через `start.cmd` после распаковки и настройки Cherry Studio.

- [Первый запуск](START-HERE.txt)
- [Модели и контрольные суммы](models.lock.json)
- [Настройки](data/config.json) и [правила поиска](config/grounding.json)
- [Реестр документов](data/projects/mgtu/sources.csv), [онлайн-источники](config/allowed_sources.json)
- [Разбор RAG](docs/GROUNDING.md) и [обслуживание](docs/MAINTENANCE.md)

Для разработки используйте Python из распакованного комплекта и запустите в этой папке:

```powershell
$python = 'C:\путь\к\v3 maksim\runtime\python\python.exe'
& $python -m unittest discover -s tests -v
```

Для локальных экспериментов с индексом используйте каталог распакованного релиза как `--kit`. Первоначальную настройку профиля Cherry сделайте по инструкции релиза.
