# Распределение работы на пять участников

Это распределение ответственности. Перед сдачей каждый участник проверяет свой блок и фиксирует фактический личный вклад.

| Участник | Блок | Основные файлы |
|---|---|---|
| Чураков А. С. | Выбор архитектуры, версии моделей и установка | `config/, scripts/download_assets.py, THIRD_PARTY.md` |
| Каруля И. С. | Справочник, происхождение контактов и векторный поиск | `data/documents/, data/tools/, src/tools/directory.py, src/retrieval/` |
| Домашев М. Н. | Маршрутизатор, RAG и команды запуска | `src/orchestration/, src/rag/, src/generation/, run.py` |
| Замиралов В. А. | Сравнение A/B, качество и latency | `scripts/run_comparison.py, data/evaluation/ab_*, experiments/ab_results.md` |
| Климов Иван | Калькулятор, границы инструментов и безопасность | `src/security/, src/tools/calculator.py, src/tools/registry.py, scripts/run_security.py, tests/, docs/security_tests.md` |

Порядок защиты: Чураков → Каруля → Домашев → Замиралов → Климов. Каждому около двух минут. Общий запуск выполняется после объединения пяти частей.
