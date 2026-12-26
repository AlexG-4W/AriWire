# API плагинов

Версия API: 0.1 (`PLUGIN_API_VERSION` в `src/ariwire/plugins/api.py`).

Плагин — это Python-пакет с entry point в группе `ariwire.plugins`. Он может импортировать только `ariwire.plugins.api` и `ariwire.core`; что из этого не изменится без новой версии API, перечислено [ниже](#на-что-можно-положиться).

**Плагин с кодом имеет те же права, что и сама программа.** Ставьте только свои или проверенные.

## Точки расширения

| Протокол | Метод реестра | Что получает | Пример |
| --- | --- | --- | --- |
| `Importer` | `add_importer` | путь к файлу → `Harness` и список `Issue`: что не перенеслось | YAML WireViz |
| `Exporter` | `add_exporter` | `Harness` и путь | BOM в Excel |
| `DrawingExporter` | `add_drawing_exporter` | готовый `Drawing` и путь | SVG, DXF, PDF |
| `Validator` | `add_validator` | `Harness` → список `Issue` | правила вашего производства |
| `DrawingStyle` | `add_style` | `Drawing`, `Harness` и `Company` → новый `Drawing`; образец — `builtin/sheet.py` | рамка и штамп по ГОСТ |
| `LibrarySource` | `add_library_source` | путь к файлу → `ForeignLibrary` и список `Issue` | трафареты `.vssx`, `builtin/visio` |
| `Inspector` | `add_inspector` | путь к файлу → строки, которые описывают его без содержимого | `ariwire inspect-stencil` |

`LibrarySource` вызывает команда `ariwire import-library`. Рисунок отдавайте в поле `picture` типа разъёма, замечания — списком `Issue`: файлы SVG и `library.toml` программа запишет сама. Перед записью она читает результат обратно, поэтому негодная библиотека не попадёт в папку пользователя.

Идентификатор (`id`) уникален внутри вида. Встроенные плагины загружаются первыми, поэтому чужой плагин с занятым `id` пропускается, а не заменяет встроенный. Если несколько плагинов берут файлы с одним расширением, работает первый, и программа об этом предупреждает. Имена entry points у разных пакетов могут совпадать. Расширения файлов (`suffixes`) пишутся строчными буквами с точкой.

## Пример

```python
# ariwire_bom_csv.py
from pathlib import Path

from ariwire.core.model import Harness
from ariwire.plugins.api import Registry


class CsvExporter:
    id = "my-bom"
    title = "BOM (.csv)"
    suffixes = (".csv",)

    def export(self, harness: Harness, path: Path) -> None:
        rows = [f"{item.id};{item.type}" for item in harness.connectors]
        path.write_text("\n".join(rows), encoding="utf-8")


class Plugin:
    name = "BOM CSV"
    requires_api = ">=0.1,<0.2"

    def register(self, registry: Registry) -> None:
        registry.add_exporter(CsvExporter())


plugin = Plugin()
```

```toml
# pyproject.toml плагина
[project]
name = "ariwire-my-bom"
version = "0.1.0"

[project.entry-points."ariwire.plugins"]
bom_csv = "ariwire_bom_csv:plugin"
```

## Установка

У установленной программы нет своего pip, поэтому внешний плагин ставится в папку пользователя:

```powershell
uv pip install --python 3.12 --target "$env:APPDATA\AriWire\plugins" .\ariwire-my-bom
uv run ariwire plugins
```

`--python 3.12` нужен, если на компьютере есть и другой Python: иначе пакеты с двоичными файлами поставятся не для той версии.

Если на компьютере нет Python и `uv`, автор плагина присылает файл `.whl`. Это обычный ZIP, его достаточно распаковать в ту же папку. В PowerShell, из папки программы:

```powershell
New-Item -ItemType Directory -Force "$env:APPDATA\AriWire\plugins"
tar -xf .\ariwire_my_bom-0.1.0-py3-none-any.whl -C "$env:APPDATA\AriWire\plugins"
.\ariwire.exe plugins
```

В программе без Python плагину доступны:

- `ariwire.plugins.api` и `ariwire.core`;
- стандартная библиотека Python 3.12, кроме `tkinter`, тестов и инструментов установки;
- библиотеки самой AriWire целиком, кроме Qt: их список и версии печатает `ariwire about`. Своя копия такой библиотеки в папке плагинов не используется, и в программе с Python тоже: встроенная находится раньше.

Другие пакеты плагин приносит с собой; пакеты с двоичными файлами нужны для Python 3.12 и Windows x64.

Плагин, который не загрузился, пропускается целиком: программа сообщает причину и работает дальше.

## На что можно положиться

| Модуль | Что обещано |
| --- | --- |
| `ariwire.plugins.api` | всё |
| `ariwire.core.base` | `Identifier`, `DataError`, `StrictModel` |
| `ariwire.core.company` | всё |
| `ariwire.core.drawing` | всё |
| `ariwire.core.fonts` | `SMALLEST_TEXT`, `one_line`, `text_width`, `fit`, `wrap` |
| `ariwire.core.model` | всё |
| `ariwire.core.parts` | `PositiveNumber`, `NotNegativeNumber`, `PinRole`, `Pin`, `LibraryConnector`, `ConnectorType`, `Core`, `CableType`, `AccessoryKind`, `Unit`, `ForeignLibrary` |
| `ariwire.core.picture` | `Positive`, `NotNegative`, `Color`, `PictureLine`, `PictureCircle`, `PictureArc`, `PictureText`, `PictureImage`, `PicturePoint`, `PictureShape`, `Picture`, `arc_angles`, `drawn` |
| `ariwire.core.validation` | `Severity`, `Issue` |

Остальные модули `ariwire.core` импортировать можно, но они меняются в любой версии. Обещаны имена, поля, параметры и значения по умолчанию, а не устройство внутри.

## Чертёж

`Drawing` состоит из фигур `Polyline`, `Rect`, `Text`, `Circle`, `Arc` и `Image` в миллиметрах, ось Y направлена вниз, углы растут по часовой стрелке. Текст можно повернуть: `Text(x, y, "Подп.", angle=270)` идёт снизу вверх от точки `x`, `y`. Экспортёр, который не читает `angle`, начертит его горизонтально, то есть неверно. `owner` говорит, какой объект жгута показывает фигура: `("connectors", "X1")`, контакт — `("connectors", "X1", "2")`; ещё бывают `connections`, `splices`, `cables`, `segments`, `nodes` с именем объекта и `("harness",)` у заголовка. Пустой `owner` — у рамок и шапок таблиц. У каждой фигуры есть `layer`: провод, таблица, текст, рамка, размер или рисунок разъёма. Формат, который не знает слоёв, может его не читать.

`Image` — картинка в рисунке разъёма: `x`, `y` — её верхний левый угол, `width` и `height` — размер, `angle` поворачивает её вокруг этого угла, `data` — готовый файл PNG или JPEG (`kind` говорит, какой). Стороны картинки и файла могут относиться по-разному: растягивайте. `corners()` возвращает углы после поворота. Формат, который не умеет хранить картинки, может начертить `crossed_frame(image)` — рамку с крестом на том же месте; так делает `builtin/dxf.py`. Файл может оказаться повреждённым: лучше начертить рамку, чем остаться без чертежа. Одинаковые картинки у разных разъёмов — один и тот же объект `data`: формат, который это умеет, может записать их один раз, как `builtin/svg.py`.

Источник типов кладёт картинку в рисунок через `PictureImage.of(data, x, y, width, height)`. Метод принимает PNG, JPEG и BMP, уменьшает большие, переводит цвета в sRGB, удаляет сведения о съёмке и поднимает `DataError`, если файл не прочитать.

## Ошибки и файлы

- Ошибку во входных данных поднимайте как `DataError` из `ariwire.core.base`: пользователь увидит её текст как есть. Любое другое исключение превращается в сообщение с именем плагина и `id` расширения, а команда останавливается.
- В `Issue.where` пишите имя объекта (`W1`) или контакт (`X1.2`): по двойному щелчку окно покажет его на чертеже. `code` — постоянное имя правила, по нему человек отключает предупреждение в проекте. Оно начинается с `id` вашего расширения и точки: `my-rules.no-price`. Другой код программа не принимает: он мог бы совпасть с её собственным, а для своих она предлагает исправления, которые удаляют провода.
- `Exporter` получает только файлы с расширениями из `suffixes`: другое имя программа отклонит, чтобы таблица не легла поверх проекта.
- Экспортёр пишет один файл, ровно по тому пути, который получил. Это временная папка системы; имя файла настоящее, кроме имён длиннее 100 знаков. Файл нужно закрыть: незакрытый не принимается, потому что его часть может ещё не попасть на диск. Готовый файл программа переносит на место. Если экспортёр упал, прежний файл остаётся, а недописанный удаляется.

## Версии API

До версии 1.0 несовместимое изменение поднимает второе число (0.1 → 0.2). После неё:

| Изменение | Версия |
| --- | --- |
| новый метод `add_*` в `Registry`; новое необязательное поле модели; новое имя в обещанных модулях | второе число: 1.0 → 1.1 |
| новое значение в списке модели (`role`, `kind`, `unit`): плагин обязан пережить незнакомое | второе число |
| новый член протокола, который реализует плагин; другие параметры метода; новая фигура, поле фигуры или слой; имя, удаление или смысл поля модели; новый вид конца, проводника или места детали | первое число: 1.1 → 2.0 |

Копия контракта хранится в `schemas/plugin-api.v*.txt`. Если изменилось хоть одно имя, поле или параметр из таблицы обещаний, а версия нет, проверка `snapshots` не пройдёт. Модель жгута — часть API: новая схема файла поднимает и версию API.

В `requires_api` указывайте обе границы, как в примере. Плагин для другой версии пропускается с сообщением `needs plugin API >=0.1,<0.2, this AriWire has 1.0`, а без верхней границы он загрузится и сломается позже.
