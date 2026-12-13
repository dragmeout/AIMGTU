# v3.1 Ассистент МГТУ

Локальный помощник студентов и преподавателей МГТУ имени Г. И. Носова в Магнитогорске. В полной сборке откройте `start.cmd` и пройдите первоначальную настройку Cherry Studio. Для остановки используйте `stop.cmd`.

Для проверки ответов откройте `benchmark.cmd` после запуска. [Описание 57 сценариев](docs/TESTS.md) · [Вопросы](tests/nosov_cases.json)

- [Первый запуск](START-HERE.txt)
- [Модели и контрольные суммы](models.lock.json)
- [Настройки](data/config.json) и [правила поиска](config/grounding.json)
- [Реестр документов](data/projects/mgtu/sources.csv), [онлайн-источники](config/allowed_sources.json)
- [Разбор RAG](docs/GROUNDING.md) и [обслуживание](docs/MAINTENANCE.md)

Для разработки используйте Python из распакованного комплекта и запустите в этой папке:

```powershell
$python = 'C:\путь\к\v3.1 Ассистент МГТУ\runtime\python\python.exe'
& $python -m unittest discover -s tests -v
```

Для локальных экспериментов с индексом используйте каталог распакованного релиза как `--kit`. Первоначальную настройку профиля Cherry сделайте по инструкции релиза.
