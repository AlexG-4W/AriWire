# Тестовые файлы

Все данные придуманы для тестов. Настоящих трафаретов, чертежей и данных заказчиков здесь быть не должно.

| Файл | Что проверяет |
| --- | --- |
| `projects/minimal.ariwire` | самый простой жгут: 2 разъёма, 1 кабель |
| `projects/branched.ariwire` | ветвление, сплайс, перекрещённые жилы, перемычка на одном разъёме, кириллица |
| `broken/broken-json.ariwire` | оборванный JSON |
| `broken/broken-newer-schema.ariwire` | файл из более новой версии AriWire |
| `broken/broken-other-format.ariwire` | JSON, который не является проектом |
| `broken/broken-extra-field.ariwire` | опечатка в имени поля |
| `broken/broken-repeated-key.ariwire` | один ключ записан дважды |
| `broken/broken-negative-length.ariwire` | отрицательная длина сегмента |
| `broken/invalid-unknown-pin.ariwire` | файл читается, но соединение ссылается на несуществующий контакт |
| `projects/shielded.ariwire` | экран, два свободных конца, жила без сечения |
| `projects/test-bench.ariwire` | испытательный стенд: 4 разъёма, ветвление, два экранированных кабеля, сплайсы земли и питания, детали, запас. Все виды вывода сверяет `tests/integration/test_bench.py` с числами, посчитанными вручную |
| `projects/test-bench-topology.ariwire` | тот же стенд, но чертится топология; держит её эталон |
| `wireviz/` | примеры YAML для импорта; написаны для тестов, а не скопированы из WireViz |
| `projects/pictured.ariwire`, `libraries/pictured/` | разъём с рисунком; выдуман для тестов |
| `photos/photo.ariwire` | разъём с картинками PNG и JPEG, растянутой и повёрнутой; эталона нет, место картинок проверяют тесты экспорта |
| `photos/broken-cut-off.png`, `photos/broken-scans.jpg` | оборванный PNG и JPEG больше чем из ста проходов: тип остаётся без рисунка, программа запускается |
| `compat/` | проекты, сохранённые первой версией; эти файлы никогда не меняются |
| `libraries/broken-unquoted-pin/` | номер контакта без кавычек |

Каждый файл из `projects/` проходит JSON Schema, читается и пишется без потерь и имеет эталон в `tests/golden/expected/`. Файлы `broken-*` должны давать понятную ошибку: один файл — одна ошибка.

Трафареты в `stencils/` собирает `tools/make_test_stencil.py`, руками их не правят:

| Файл | Что проверяет |
| --- | --- |
| `synthetic-2-shapes.vssx` | разъём с Shape Data и разъём без них |
| `synthetic-geometry.vssx` | линии, дуги, эллипсы, группы, поворот, отражение, масштаб, тексты, слои, цвета, картинка EMF |
| `synthetic-photos.vssx` | картинки PNG и JPEG: целая, обрезанная, повёрнутая, отражённая, в группе, повреждённая |
| `synthetic-broken-archive.vssx` | оборванный архив |
| `synthetic-broken-entity.vssx` | внешняя сущность XML |
| `synthetic-broken-xml.vssx` | оборванный XML |
| `synthetic-broken-no-masters.vssx` | трафарет без мастеров |
| `synthetic-broken-other-file.vssx` | ZIP, который не из Visio |
| `synthetic-old-format.vss` | начало файла старого двоичного формата |

Файлы следующей версии хранить не нужно: `tests/integration/test_next_version.py` каждый раз получает их от копии программы с поднятыми версиями.

`projects-old/` — по одному файлу на каждую старую версию схемы, для тестов перевода: `v1.ariwire` записан последней программой со схемой 1. Эти файлы тоже не меняются.

Тесты на настоящих трафаретах помечаются `@pytest.mark.real_data` и берут файлы из папки `ARIWIRE_REAL_STENCILS`. Без этой переменной они пропускаются.
