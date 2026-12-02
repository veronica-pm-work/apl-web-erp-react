# Данные базы EWM Xnet (сварка): WPS, WPQR, справочники

> Выгрузка 27.11.2026 из копии базы `DB.zip` (PostgreSQL 10, программа EWM WPS Manager + Xnet), которую прислала Вероника.
> Оригинал не изменялся, копия открывалась только на чтение. Назначение — источник для журнала WPS в WEB ERP
> (`app/wps.py`, таблицы `wps_journal` / `wps_weld`). Пока это справка: в программу ничего не загружено.
> Как обратиться к базе ещё раз — раздел 7.

## 1. Что в базе
| База | Таблица | Строк | Что это |
|---|---|---|---|
| EWMWPS | WPS | 191 | карты сварки; **25 — APL Production AS**, 166 — образцы EWM AG |
| EWMWPS | WPQRs | 39 | аттестации процедур |
| EWMWPS | EinzelheitenSchweissens | 343 | параметры прохода (ток, напряжение, скорость) |
| EWMWPS | Raupes | 483 | проходы WPS → параметры + присадка + газ |
| EWMWPS | Werkstoffes | 79 | основные материалы и группы ISO/TR 15608 |
| EWMWPS | Materialiens | 18 | присадки (справочник) |
| EWMWPS | Gases | 20 | газы (справочник) |
| EWMWPS | Schweisszusatzs / Schutzgas / Zeichnungs | по 191 | присадка, газ и эскиз шва конкретной WPS |
| Xnet | Naehte, Devices, LogEvents | 84 / 2 / 77 | **тест** 13–14.07.2022, аппарат «TITAN 350A»; рабочих данных нет |

## 2. 25 WPS APL Production AS

| Id | № WPS | pWPS | Соед. | Материал 1 | Материал 2 | Группа | t1 | t2 | Ø нар. | Полож. | Подогрев °C | Межпр. °C | Механиз. | Норма | Проходов | Создана | Автор | Заказчик |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 167 | 167 | 1 | стык |  |  |  |  |  | 0 |  |  |  | manuel |  | 0 | 21/03/2022 | valeri |  |
| 189 | pWPS.136.10.FW.sl | 1 | тавр | X5CrNiMo17-12-2 1.4401 | X2CrNiMoN22-5-3 1.4462 | 8.1 | 10 | 10 | 114 | PH |  |  | teilmechanisch | EN ISO 15614 | 1 | 05.04.2022 | dmitri |  |
| 192 | pWPS.41+21.8,1 | 1 | стык | X5CrNiMo17-12-2 1.4401 | X5CrNiMo17-12-2 1.4401 | 8,1 | 6 | 6 | 0 | PA |  | 150 | automatisiert | EN ISO 15614 | 3 | 06.04.2022 | dmitri | APL |
| 194 | 135-1,2-8,8-V | 1 | стык | S355J2 1.0577 | S355J2 1.0577 | 1.2 | 8,8 | 8,8 | 88.9 | H-L045 |  |  | teilmechanisch | EN ISO 15614 | 3 | 21.02.2014 | admin | APL |
| 195 | 135-1.2-25-V | 1 | стык | S355J2 1.0577 | S355J2 1.0577 | 1.2 | 25 | 25 | 0 | PA |  |  | manuel | EN ISO 15614 | 15 | 25.03.2014 | admin | APL |
| 196 | 135-1,2-10-T | 1 | тавр | S355J2 1.0577 | S355J2 1.0577 | 1.2 | 10 | 10 | 0 | PB |  |  | teilmechanisch | EN ISO 15614 | 1 | 21.02.2014 | admin | APL |
| 197 | 135-1.2-30-T | 1 | тавр | S355J2 1.0577 | S355J2 1.0577 | 1.2 | 30 | 30 | 0 | PB |  | ≤250 | teilmechanisch | EN ISO 15614 | 3 | 17.03.2014 | admin | APL |
| 198 | 135-8.1-6.0-V | 1 | стык | X5CrNiMo17-12-2 1.4401 | X5CrNiMo17-12-2 1.4401 | 8,1 | 6 | 6 | 0 |  |  | max 100 | teilmechanisch | EN ISO 15614 | 2 | 23.09.2015 | admin | APL |
| 199 | 141-1.2-C17-7 | 1 | стык | S235JR 1.0038 | S235JR 1.0038 | 1.1 | 2.9 | 2.9 | 0 |  |  |  | manuel |  | 2 | 12.04.2022 | admin | APL |
| 200 | 141-1.2-C17-4 | 1 | стык | S235JR 1.0038 | S235JR 1.0038 | 1.1 | 2.3 | 2.3 | 21.3 | H-L045 |  |  | manuel | EN ISO 15614 | 1 | 14.07.2008 | admin | APL |
| 201 | 7-7110-5 | 1 | стык | S235JR 1.0038 | S235JR 1.0038 | 1.1 | 6 | 6 | 0 | PA |  |  | manuel | EN ISO 15614 | 3 | 15.07.2007 | admin | APL |
| 202 | 141-1.2-C17-5 | 1 | стык | S355JR 1.0045 | S355JR 1.0045 | 1.2 | 4.5 | 4.5 | 21.3 |  |  |  | manuel | EN ISO 15614 | 2 | 13.04.2022 | admin | APL |
| 203 | 141-1.2-8-V | 1 | стык | S355JR 1.0045 | S355JR 1.0045 | 1.2 | 8 | 8 | 89 | PA |  |  | manuel | EN ISO 15614 | 4 | 1.02.2016 | admin | APL |
| 204 | pWPS.136.1,2.10,1.T3sl | 1 | тавр | S355J2 1.0577 | X2CrNiMoN22-5-3 1.4462 | 1.2 | 6 | 10 | 114 | PH | 10 |  | manuel | EN ISO 15614 | 1 | 19.04.2022 | dmitri | APL |
| 206 | 141-1.2-6.3+25-T | 1 | тавр | S355J2 1.0577 | S355J2 1.0577 | 1.2 | 6,3 | 25 | 48 | PB |  |  | manuel | EN ISO 15614 | 1 | 31.01.2018 | dmitri | APL |
| 207 | 16Mo3BW(T)141 | 1 | тавр | 16 Mo 3 1.5415 | 16 Mo 3 1.5415 |  | 15 | 12 | 50 | PH |  |  | manuel | EN ISO 15614 | 3 | 26.04.2022 | dmitri | APL |
| 208 | BW(T)141.1,2 | 1 | тавр |  |  |  | 12 | 3 | 50 | PH |  |  | manuel |  | 3 | 26.04.2022 | dmitri |  |
| 209 | M1.41.C17.1,2ml |  | стык | S235JR 1.0038 | S235JR 1.0038 | 1.1 | 3 | 3 | 180 | PA | +10 | ≤250 | manuel | EN 5817-C | 2 | 26.04.2022 | dmitri | Maritime Protection AS |
| 211 | M2.41.T3.1,2sl |  | тавр | S235JR 1.0038 | S235JR 1.0038 | 1.1 | 20 | 3 | 400 | PB |  |  | manuel | EN 5917-C | 2 | 26.04.2022 | dmitri | Maritime Protection AS |
| 212 | M3.41.U5.1,2 |  | торец | S235JR 1.0038 | S235JR 1.0038 | 1.1 | 3 | 3 | 33 | PB |  |  | manuel | EN 5817 | 2 | 26.04.2022 | dmitri | Maritime Protection AS |
| 213 | M4.41.C17.1,2ml |  | стык | S235JR 1.0038 | S235JR 1.0038 | 1.1 | 3 | 3 | 33 | PA | +10 | ≤250 | manuel | EN 5817-C | 2 | 26.04.2022 |  | Maritime Protection AS |
| 214 | A2.41.T3.8,2+8,1 |  | тавр | 1.4835 | X2CrNi18-9 1.4307 | 8.2 | 10 | 3 | 340 | PB |  |  | manuel | EN ISO 5817 -C | 2 | 02.05.2022 | dmitri | Andritz |
| 221 | A1.41.C17.8,2ml |  | стык | 1.4835 | 1.4835 | 8.2 | 3 | 3 | 330 | PA |  |  | manuel |  | 2 | 02.05.2022 | admin |  |
| 222 | 222 | 1 | стык |  |  |  |  |  | 0 |  |  |  | manuel |  | 1 | 14.07.2022 | dmitri |  |
| 223 | 223 | 1 | стык |  |  |  |  |  | 0 |  |  |  | manuel |  | 2 | 14.07.2022 | dmitri |  |


pWPS = 1 — предварительная (ещё не аттестована). Пустая строка (`Id 167` и т.п.) — заготовка без данных.

## 3. Проходы 25 WPS APL (параметры)

| № WPS | Проход | Слой | Процесс | Ø пров. | Ток, А | U, В | Полярн. | Подача | Скорость | Q, кДж/мм | Присадка | Газ | Расход л/мин |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| pWPS.136.10.FW.sl | 1 |  | 136 MAG порошковой проволокой | 1.2 | 155-175 | 21-23 |  |  | 15-19 cm/min |  | T 22 9 3 N L P M/C1 / DW329AP | M21 | 22-24 |
| pWPS.41+21.8,1 | 1 |  | 141 TIG with welding consumable | 2.0 | 150 | 15 | DC - |  | 1.78 mm/s | 1.008-1.109 | W 19 12 3 L Si -EN ISO 14343-A / Exaton | I1 |  |
| pWPS.41+21.8,1 | 2 |  | 141 TIG with welding consumable | 2.0 | 155 | 15-16 | DC - |  | 1.45 mm/s | 1.008-1.109 | W 19 12 3 L Si -EN ISO 14343-A / Exaton | I1 |  |
| pWPS.41+21.8,1 | 3 |  | 121 SAW solid wire | 2.4 | 300 | 31 | DC + |  | 10 mm/s | 1.080 | S 19 9 3 L - EN ISO 14343-A / Exaton | SA AF 2 5644 DC H5 |  |
| 135-1,2-8,8-V | 1 |  | 135 MAG solid wire | 1.0 | 90 | 16.5-17 | DC + |  | 1.75 mm/s | 0.679-0.699 | G 42 5 M21/ C1 3Si - EN ISO 14341-A / HTW-50 | M21-ArC-18 | 12-15 |
| 135-1,2-8,8-V | 2 |  | 135 MAG solid wire | 1.0 | 110 | 18 | DC + |  | 1.4 mm/s | 1.131 | G 42 5 M21/ C1 3Si - EN ISO 14341-A / HTW-50 | M21-ArC-18 | 12-15 |
| 135-1,2-8,8-V | 3 |  | 135 MAG solid wire | 1.0 | 100 | 18 | DC + |  | 1.07 mm/s | 1.346 | G 42 5 M21/ C1 3Si - EN ISO 14341-A / HTW-50 | M21-ArC-18 | 12-15 |
| 135-1.2-25-V | 1 |  | 135 MAG solid wire | 1.0 | 105-115 | 18-19 |  |  | 1.75 |  | G42 5 M21/ C1 3Si -- DIN EN ISO 14341-A / HTW-50 | M21-ArC-18 | 12-18 |
| 135-1.2-25-V | 2 |  | 135 MAG solid wire | 1.0 | 140-160 | 21-22 |  |  | 2.5 |  | G42 5 M21/ C1 3Si -- DIN EN ISO 14341-A / HTW-50 | M21-ArC-18 | 12-18 |
| 135-1.2-25-V | 3 |  | 135 MAG solid wire | 1.0 | 210-220 | 29-30 |  |  | 2.41 |  | G42 5 M21/ C1 3Si -- DIN EN ISO 14341-A / HTW-50 | M21-ArC-18 | 12-18 |
| 135-1.2-25-V | 4 |  | 135 MAG solid wire | 1.0 | 215-230 | 30-32 |  |  | 3.6-4.3 |  | G42 5 M21/ C1 3Si -- DIN EN ISO 14341-A / HTW-50 | M21-ArC-18 | 12-18 |
| 135-1.2-25-V | 5 |  | 135 MAG solid wire | 1.0 | 215-230 | 30-32 |  |  | 3.6-4.3 |  | G42 5 M21/ C1 3Si -- DIN EN ISO 14341-A / HTW-50 | M21-ArC-18 | 12-18 |
| 135-1.2-25-V | 6 |  | 135 MAG solid wire | 1.0 | 215-230 | 30-32 |  |  | 3.6-4.3 |  | G42 5 M21/ C1 3Si -- DIN EN ISO 14341-A / HTW-50 | M21-ArC-18 | 12-18 |
| 135-1.2-25-V | 7 |  | 135 MAG solid wire | 1.0 | 215-230 | 30-32 |  |  | 3.6-4.3 |  | G42 5 M21/ C1 3Si -- DIN EN ISO 14341-A / HTW-50 | M21-ArC-18 | 12-18 |
| 135-1.2-25-V | 8 |  | 135 MAG solid wire | 1.0 | 215-230 | 30-32 |  |  | 3.6-4.3 |  | G42 5 M21/ C1 3Si -- DIN EN ISO 14341-A / HTW-50 | M21-ArC-18 | 12-18 |
| 135-1.2-25-V | 9 |  | 135 MAG solid wire | 1.0 | 215-230 | 30-32 |  |  | 3.6-4.3 |  | G42 5 M21/ C1 3Si -- DIN EN ISO 14341-A / HTW-50 | M21-ArC-18 | 12-18 |
| 135-1.2-25-V | 10 |  | 135 MAG solid wire | 1.0 | 215-230 | 30-32 |  |  | 3.6-4.3 |  | G42 5 M21/ C1 3Si -- DIN EN ISO 14341-A / HTW-50 | M21-ArC-18 | 12-18 |
| 135-1.2-25-V | 11 |  | 135 MAG solid wire | 1.0 | 215-230 | 30-32 |  |  | 3.6-4.3 |  | G42 5 M21/ C1 3Si -- DIN EN ISO 14341-A / HTW-50 | M21-ArC-18 | 12-18 |
| 135-1.2-25-V | 12 |  | 135 MAG solid wire | 1.0 | 215-230 | 30-32 |  |  | 3.6-4.3 |  | G42 5 M21/ C1 3Si -- DIN EN ISO 14341-A / HTW-50 | M21-ArC-18 | 12-18 |
| 135-1.2-25-V | 13 |  | 135 MAG solid wire | 1.0 | 215-230 | 30-32 |  |  | 3.6-4.3 |  | G42 5 M21/ C1 3Si -- DIN EN ISO 14341-A / HTW-50 | M21-ArC-18 | 12-18 |
| 135-1.2-25-V | 14 |  | 135 MAG solid wire | 1.0 | 215-230 | 30-32 |  |  | 3.6-4.3 |  | G42 5 M21/ C1 3Si -- DIN EN ISO 14341-A / HTW-50 | M21-ArC-18 | 12-18 |
| 135-1.2-25-V | 15 |  | 135 MAG solid wire | 1.0 | 215-230 | 30-32 |  |  | 3.6-4.3 |  | G42 5 M21/ C1 3Si -- DIN EN ISO 14341-A / HTW-50 | M21-ArC-18 | 12-18 |
| 135-1,2-10-T | 1 |  | 135 MAG solid wire | 1.0 | 220 | 23 |  |  | 8 |  | G42 5 M21/ C1 3Si DIN EN ISO 14341-A / HTW-50 | M21-ArC-18 |  |
| 135-1.2-30-T | 1 |  | 135 MAG solid wire | 1.0 | 280-300 | 29-30 |  |  | 42 |  | G 42 5 C1/M21 3Si1 -- DIN EN ISO 14341-A / HTW-50 | M21-ArC-18 | 16 |
| 135-1.2-30-T | 2 |  | 135 MAG solid wire | 1.0 | 260-280 | 28-30 |  |  | 42 |  | G 42 5 C1/M21 3Si1 -- DIN EN ISO 14341-A / HTW-50 | M21-ArC-18 | 16 |
| 135-1.2-30-T | 3 |  | 135 MAG solid wire | 1.0 | 260-280 | 28-30 |  |  | 42 |  | G 42 5 C1/M21 3Si1 -- DIN EN ISO 14341-A / HTW-50 | M21-ArC-18 | 16 |
| 135-8.1-6.0-V | 1 |  | 135 MAG coldArc | 1.0 | 100-110 | 19 |  |  | 3.33-3.6 |  | G 19 9 L Si -- DIN EN ISO 14343-A / SW 308 LSi | M12-ArC-2,5 | 16-21 |
| 135-8.1-6.0-V | 2 |  | 135 MAG coldArc | 1.0 | 175 | 25.5 |  |  | 6.3-6.6 |  | G 19 9 L Si -- DIN EN ISO 14343-A / SW 308 LSi | M12-ArC-2,5 | 16-21 |
| 141-1.2-C17-7 | 1 |  | 141 TIG with welding consumable | 1.6 | 50 | 11 | DC - |  | 1.16 |  | W 46 5 / W3Si 1 -- DIN EN ISO 636-A / W3 Si1 | I1 | 8 |
| 141-1.2-C17-7 | 2 |  | 141 TIG with welding consumable | 1.6 | 55 | 11 | DC - |  | 1 |  | W 46 5 / W3Si 1 -- DIN EN ISO 636-A / W3 Si1 | I1 | 8 |
| 141-1.2-C17-4 | 1 |  | 141 TIG with welding consumable | 1.6 | 50-60 | 11 |  |  | 1.16 |  | W 46 5 / W3Si 1 -- DIN EN ISO 636-A / Elga tig 100 | I1 | 10 |
| 7-7110-5 | 1 |  | 141 TIG with welding consumable | 2.4 | 150-170 | 16-18 |  |  | 3.05 |  | W 46 5 3Si1 -- EN ISO 636 A / ElgaTig 100 | I1 | 8-10 |
| 7-7110-5 | 2 |  | 141 TIG with welding consumable | 2.4 | 170-190 | 18-20 |  |  | 2.5 |  | W 46 5 3Si1 -- EN ISO 636 A / ElgaTig 100 | I1 | 8-10 |
| 7-7110-5 | 3 |  | 141 TIG with welding consumable | 2.4 | 150-170 | 16-18 |  |  | 3.6 |  | W 46 5 3Si1 -- EN ISO 636 A / ElgaTig 100 | I1 | 8-10 |
| 141-1.2-C17-5 | 1 |  | 141 TIG with welding consumable | 2.0 | 70-80 | 12 |  |  | 1.08 |  | W 46 5 3Si1 -- EN ISO 636 A / ElgaTig 100 | I1 | 10 |
| 141-1.2-C17-5 | 2 |  | 141 TIG with welding consumable | 2.0 | 90-100 | 12 |  |  | 1 |  | W 46 5 3Si1 -- EN ISO 636 A / ElgaTig 100 | I1 | 10 |
| 141-1.2-8-V | 1 |  | 141 TIG with welding consumable | 2.0 | 130 | 11-12 | DC - |  | 5 cm/min |  | W 46 5 3Si1 -- EN ISO 636 A / ElgaTig 100 | I1 | 8-10 |
| 141-1.2-8-V | 2 |  | 141 TIG with welding consumable | 2.0 | 160 | 12-13 | DC - |  | 5 cm/min |  | W 46 5 3Si1 -- EN ISO 636 A / ElgaTig 100 | I1 | 8-10 |
| 141-1.2-8-V | 3 |  | 141 TIG with welding consumable | 2.0 | 160 | 12-13 | DC - |  | 5 cm/min |  | W 46 5 3Si1 -- EN ISO 636 A / ElgaTig 100 | I1 | 8-10 |
| 141-1.2-8-V | 4 |  | 141 TIG with welding consumable | 2.0 | 160 | 12-13 | DC - |  | 5 cm/min |  | W 46 5 3Si1 -- EN ISO 636 A / ElgaTig 100 | I1 | 8-10 |
| pWPS.136.1,2.10,1.T3sl | 1 |  | 136 MAG flux-cored wire | 1.2 | 155-172 | 21-23 |  |  | 3-3.3 |  | ISO 17633-A-T 23 12 2 L R M/C 3 / DW 309MoLP | M21-ArC-18 | 22-24 |
| 141-1.2-6.3+25-T | 1 |  | 141 TIG with welding consumable | 2.4 | 155-170 | 12-14 |  |  | 1,4-1.8 |  | W 46 5 3Si1 -- EN ISO 636 A / ElgaTig 100 | I1 | 8-10 |
| 16Mo3BW(T)141 | 1 |  | 141 TIG with welding consumable | 2.0 | 180 | 14 | DC - |  | 6 cm/min | 1.764 | W MoSi -- DIN EN ISO 21952-A / 181CR | I1 | 8-10 |
| 16Mo3BW(T)141 | 2 |  | 141 TIG with welding consumable | 2.4 | 200 | 15 | DC - |  | 6-7 cm/min | 1.800-2.100 | W MoSi -- DIN EN ISO 21952-A / 181CR | I1 | 8-10 |
| 16Mo3BW(T)141 | 3 |  | 141 TIG with welding consumable | 2.4 | 160 | 14 | DC - |  | 5-6 cm/min | 1.568-1.882 | W MoSi -- DIN EN ISO 21952-A / 181CR | I1 | 8-10 |
| BW(T)141.1,2 | 1 |  | 141 TIG with welding consumable | 2.0 | 140 | 12 | DC - |  | 4 cm/min |  | W 46 5 3Si1 -- EN ISO 636 A / ElgaTig 100 | I1 |  |
| BW(T)141.1,2 | 2 |  | 141 TIG with welding consumable | 2.0 | 150 | 12 | DC - |  | 5-7 cm/min |  | W 46 5 3Si1 -- EN ISO 636 A / ElgaTig 100 | I1 |  |
| BW(T)141.1,2 | 3 |  | 141 TIG with welding consumable | 2.0 | 150 | 12 | DC - |  | 5-7 cm/min |  | W 46 5 3Si1 -- EN ISO 636 A / ElgaTig 100 | I1 |  |
| M1.41.C17.1,2ml | 1 |  | 141 TIG with welding consumable | 1.6 | 60-70 | 10 | DC - |  | 3 cm/min |  | W 46 5 3Si1 -- EN ISO 636 A / ElgaTig 100 | I1 | 8-10 |
| M1.41.C17.1,2ml | 2 |  | 141 TIG with welding consumable | 1.6 | 90-100 | 12 | DC - |  | 5 cm/min |  | W 46 5 3Si1 -- EN ISO 636 A / ElgaTig 100 | I1 | 8-10 |
| M2.41.T3.1,2sl | 1 |  | 141 TIG with welding consumable |  | 100-120 | 12-14 | DC - |  | 6 cm/min |  | W 46 5 3Si1 -- EN ISO 636 A / ElgaTig 100 | I1 | 8-10 |
| M2.41.T3.1,2sl | 2 |  | 141 TIG with welding consumable |  | 100-120 | 12-14 | DC - |  | 6 cm/min |  | W 46 5 3Si1 -- EN ISO 636 A / ElgaTig 100 | I1 | 8-10 |
| M3.41.U5.1,2 | 1 |  | 141 TIG with welding consumable | 1.6-2.0 | 90-100 | 11-12 | DC - |  | 6 cm/min |  | W 46 5 3Si1 -- EN ISO 636 A / ElgaTig 100 | I1 | 8-10 |
| M3.41.U5.1,2 | 2 |  | 141 TIG with welding consumable | 1.6-2.0 | 90-100 | 11-12 | DC - |  | 6 cm/min |  | W 46 5 3Si1 -- EN ISO 636 A / ElgaTig 100 | I1 | 8-10 |
| M4.41.C17.1,2ml | 1 |  | 141 TIG with welding consumable | 1.6 | 60-70 | 10 | DC - |  | 3 cm/min |  | W 46 5 3Si1 -- EN ISO 636 A / ElgaTig 100 | I1 | 8-10 |
| M4.41.C17.1,2ml | 2 |  | 141 TIG with welding consumable | 1.6 | 90-100 | 12 | DC - |  | 5 cm/min |  | W 46 5 3Si1 -- EN ISO 636 A / ElgaTig 100 | I1 | 8-10 |
| A2.41.T3.8,2+8,1 | 1 |  | 141 TIG with welding consumable | 2.0 | 110-130 | 14-15 |  |  | 6 cm/min |  | S Ni 6625 (NiCr22Mo9Nb) -- DIN EN ISO 18274 / Sanicro 60 | I1 | 8-10 |
| A2.41.T3.8,2+8,1 | 2 |  | 141 TIG with welding consumable | 2.0 | 110-130 | 14-15 |  |  | 6 cm/min |  | S Ni 6625 (NiCr22Mo9Nb) -- DIN EN ISO 18274 / Sanicro 60 | I1 | 8-10 |
| A1.41.C17.8,2ml | 1 |  | 141 TIG with welding consumable | 1.6 | 85-95 | 11-12 |  |  | 4 cm/min |  | 253MA | I1 | 8-10 |
| A1.41.C17.8,2ml | 2 |  | 141 TIG with welding consumable | 1.6 | 85-95 | 11-12 |  |  | 4 cm/min |  | 253MA | I1 | 8-10 |
| 222 | 1 |  | 136 MAG flux-cored wire | 1,20 mm | 0.0 | 0.0 | DC + | 0.0 | mm/s | 0.000 | FCW CrNi - Rutile | Ar-82/CO2-18 (M21) |  |
| 223 | 1 |  | 136 MAG flux-cored wire | 1,20 mm | 0.0 | 0.0 | DC + | 0.0 | mm/s | 0.000 | FCW CrNi - Rutile | Ar-82/CO2-18 (M21) |  |
| 223 | 2 |  | 136 MAG flux-cored wire | 1,20 mm | 0.0 | 0.0 | DC + | 0.0 | mm/s | 0.000 | FCW CrNi - Rutile | Ar-82/CO2-18 (M21) |  |


## 4. WPQR (39)

| Id | № WPQR | Изготовитель | Материал 1 | Материал 2 | Группа | t min | t max | Процесс | Присадка | Газ | Полярн. | Полож. | Основание | Дата |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 01 202 644-V-220098-001-12 | EWM AG | S355J2+N 1.0557 1.2 | S355J2+N 1.0557 1.2 | 1.1 | 3 | 24 | 135 MAG rootArc | G 46 4 M21 3Si1 / 42 2 C1 3Si1 -- DIN EN ISO 14341-A | M21-ArC-18 | DC + | PA | DIN EN ISO 15612 / 15614 -1 |  |
| 2 | 01 202 644-V-220098-002-12 | EWM AG | S355J2+N 1.0557 1.2 | S355J2+N 1.0557 1.2 | 1.1 | 3 | 24 | 135 MAG forceArc | G 46 4 M21 4Si1 / 42 2 C1 4Si1 -- DIN EN ISO 14341-A | M21-ArC-18 | DC + | PA | DIN EN ISO 15612 / 15614 -1 | 15.05.2012 |
| 3 | 01 202 644-V-220098-003-12 | EWM AG | S355J2+N 1.0557 1.2 | S355J2+N 1.0557 1.2 | 1.1 | 3,0 | 7,2 | 135 MAG Massivdraht | G 46 4 C1/M21 4Si1 -- DIN EN ISO 14341-A | M21-ArC-18 | DC + | PB | DIN EN ISO 15612 / 15614-1 |  |
| 4 | 01 202 644-V-220098-004-12 | EWM AG | S355J2+N 1.0557 1.2 | S355J2+N 1.0557 1.2 | 1.1 | 7,5 | 18 | 135 MAG forceArc | G42 5 M21/ C1 3Si -- DIN EN ISO 14341-A | M21-ArC-18 | DC + | PB | DIN EN ISO 15612 / 15614 -1 | 06.06.2012 |
| 5 | 01 202 644-V-220098-005-12 | EWM AG | S235JR 1.0038 1.1 | S235JR 1.0038 1.1 | 1.1 | 3 | 7,2 | 135 MAG Massivdraht | G 46 4 M21 3Si1 / 42 2 C1 3Si1 -- DIN EN ISO 14341-A | M21-ArC-18 | DC + | PB | DIN EN ISO 15612 / 15614-1 |  |
| 6 | 01 202 644-V-220098-006-12 | EWM AG | S235JR 1.0038 1.1 | S235JR 1.0038 1.1 | 1.1 | 1,4 | 4 | 135 MAG Massivdraht | G 46 4 M21 3Si1 / 42 2 C1 3Si1 -- DIN EN ISO 14341-A | M21-ArC-18 | DC + | PB | DIN EN 15612 / 15614 -1 | 06.06.2012 |
| 7 | 01 202 644-V-220098-007-12 | EWM AG | S235JR 1.0038 1.1 | S235JR 1.0038 1.1 | 1.1 | 7,5 | 18 | 135 MAG Massivdraht | G42 5 M21/ C1 3Si -- DIN EN ISO 14341-A | M21-ArC-18 | DC + | PB | DIN EN ISO 15612 / 15614 -1 | 06.06.2012 |
| 8 | 01 202 644-V-220098-008-12 | EWM AG | S355J2+N 1.0557 1.2 | S355J2+N 1.0557 1.2 | 1.1 | 5 |  | 135 MAG forceArc | G 46 4 C1/M21 4Si1 -- DIN EN ISO 14341-A | M21-ArC-18 | DC + | PB |  | 06.06.2012 |
| 9 | 01 202 644-V-220098-009-12 | EWM AG | S235JR 1.0038 1.1 | S235JR 1.0038 1.1 | 1.1 | 1,4 | 4,0 | 135 MAG Massivdraht | G 46 4 M21 3Si1 / 42 2 C1 3Si1 -- DIN EN ISO 14341-A | M21-ArC-18 | DC + | PB | DIN EN ISO 15614-1 | 27.07.2012 |
| 10 | 01 202 644-V-220098-010-12 | EWM AG | S235JR 1.0038 1.1 | S235JR 1.0038 1.1 | 1.1 | 3 | 7,2 | 135 MAG Massivdraht | G42 5 M21/ C1 3Si -- DIN EN ISO 14341-A | M21-ArC-18 | DC + | PB | DIN EN ISO 15612 / 15614-1 | 27.07.2012 |
| 11 | 01 202 644-V-220098-011-12 | EWM AG | S235JR 1.0038 1.1 | S235JR 1.0038 1.1 | 1.1 | 7,5 | 18 | 135 MAG Massivdraht | G42 5 M21/ C1 3Si -- DIN EN ISO 14341-A | M21-ArC-18 | DC + | PB | DIN EN ISO 15612 / 15614 - 1 | 06.06.2012 |
| 12 | 01 202 644-V-220098-012-12 | EWM AG | S355J2+N 1.0557 1.2 | S355J2+N 1.0557 1.2 | 1.1 | 3 | 24 | 135 MAG coldArc | G 46 4 M21 4Si1 / 42 2 C1 4Si1 -- DIN EN ISO 14341-A | M21-ArC-18 | DC + | PA | DIN EN ISO 15612 / 15614 -1 |  |
| 13 | 01 202 644-V-220098-015-12 | EWM AG | S235JR 1.0038 1.1 | S235JR 1.0038 1.1 | 1.1 | 3 | 7,7 | 135 MAG Massivdraht | G42 5 M21/ C1 3Si -- DIN EN ISO 14341-A | M21-ArC-18 | DC + | PF | DIN EN ISO 15612 / 15614-1 | 06.06.2012 |
| 14 | 226 715 14 084-01/02 | EWM AG | S355 J2 (1.0577) (1.2) | S355 J2 (1.0577) (1.2) | 1.1 | 3 | 12 | 111 E-Hand | DIN EN ISO 2560-A -- E 38 2 RB 12 |  | DC + | keine Einschränkungen / no limitation | DIN EN ISO 15612 / 15614 -1 | 11.09.2014 |
| 15 | 226 715 14 084-03 -PA-PC | EWM AG | S355 J2 (1.0577) (1.2) | S355 J2 (1.0577) (1.2) | 1.1 | 3 | 24 | 111 E-Hand | DIN EN ISO 2560-A -- E 38 2 RB 12 |  | DC + | keine Einschränkungen / no limitation | DIN EN ISO 15612 / 15614 -1 | 10.09.2014 |
| 16 | 226 715 14 084-03 -PF | EWM AG | S355 J2 (1.0577) (1.2) | S355 J2 (1.0577) (1.2) | 1.1 | 3 | 24 | 111 E-Hand | DIN EN ISO 2560-A -- E 38 2 RB 12 |  | DC + | keine Einschränkungen / no limitation | DIN EN ISO 15612 / 15614 -1 | 10.09.2014 |
| 17 | 226 715 14 084-04/05 - PA-PB | EWM AG | S355 J2 (1.0577) (1.2) | S355 J2 (1.0577) (1.2) | 1.1 | 10 | 40 | 111 E-Hand | DIN EN ISO 2560-A -- E 38 2 RB 12 |  | DC + | keine Einschränkungen / no limitation | DIN EN ISO 15612 / 15614 -1 |  |
| 18 | 226 715 14 084-04/05 -PF-PD | EWM AG | S355 J2 (1.0577) (1.2) | S355 J2 (1.0577) (1.2) | 1.1 | 10 | 40 | 111 E-Hand | DIN EN ISO 2560-A -- E 38 2 RB 12 |  | DC + | keine Einschränkungen / no limitation | DIN EN ISO 15612 / 15614 -1 |  |
| 19 | 226 715 14 084-06 | EWM AG | S355J2+N 1.0557 1.2 | S355J2+N 1.0557 1.2 | 1.1 | 3 | 24 | 135 MAG Massivdraht | G 46 4 M21 3Si1 / 42 2 C1 3Si1 -- DIN EN ISO 14341-A | M21-ArC-18 | DC + | PA, PF | DIN EN ISO 15612 / 15614 -1 | 18.09.2014 |
| 20 | 226 715 14 084-10 | EWM AG | S235JR 1.0038 1.1 | S235JR 1.0038 1.1 | 1.1 | 2,5 | 10,0 | 135 MAG Massivdraht | G42 5 M21/ C1 3Si -- DIN EN ISO 14341-A | M21-ArC-18 | DC + | PF | DIN EN ISO 15612 / 15614 - 1 | 10.09.2014 |
| 21 | 226 715 14 084-11/12 | EWM AG | S355J2+N 1.0557 1.2 | S355J2+N 1.0557 1.2 | 1.1 | 7,5 | 30 | 135 MAG Massivdraht | G 46 4 M21 3Si1 / 42 2 C1 3Si1 -- DIN EN ISO 14341-A | M21-ArC-18 | DC + | PA, PB | DIN EN ISO 15612 / 15614 -1 | 12.09.2014 |
| 22 | 226 715 14 084-11/12-PF | EWM AG | S355J2+N 1.0557 1.2 | S355J2+N 1.0557 1.2 | 1.1 | 7,5 | 30 | 135 MAG Massivdraht | G 46 4 M21 3Si1 / 42 2 C1 3Si1 -- DIN EN ISO 14341-A | M21-ArC-18 | DC + | PB | DIN EN ISO 15612 / 15614 -1 | 12.09.2014 |
| 23 | 226 715 14 084-13/14-PA-PB | EWM AG | S355 J2 (1.0577) (1.2) | S355 J2 (1.0577) (1.2) | 1.1 | 5 |  | 135 MAG Massivdraht | G 46 4 M21 3Si1 / 42 2 C1 3Si1 -- DIN EN ISO 14341-A | M21-ArC-18 | DC + | PA, PB | DIN EN ISO 15612 / 15614 -1 | 17.09.2014 |
| 24 | 226 715 14 084-13/14-PF | EWM AG | S355 J2 (1.0577) (1.2) | S355 J2 (1.0577) (1.2) | 1.1 | 5 |  | 135 MAG Massivdraht | G 46 4 M21 3Si1 / 42 2 C1 3Si1 -- DIN EN ISO 14341-A | M21-ArC-18 | DC + | PF | DIN EN ISO 15612 / 15614 -1 | 17.09.2014 |
| 30 | 11111111 | APL Production AS | S235JR 1.0038 1.1 | S235JR 1.0038 1.1 | 1.1 | 8 | 10 | 135 MAG solid wire | E Fe 8 -- DIN EN 14700 | M21-ArC-18 | DC + | PA | 111111 | 21.03.2022 |
| 34 | P.2022.0005 | APL Production AS | X5CrNiMo17-12-2 1.4401 | X2CrNiMoN22-5-3 1.4462 | 8.1 | 10 | 3 | 136 MAG порошковой проволокой | T 22 9 3 N L P M/C1 | M21 | DC + | PH | 15614 | 1.03.2022 |
| 36 | 475.14.01.0146ES-0028 | APL Production AS | S355J2 1.0577 | S355J2 1.0577 |  | 3 | 17,6 | 135 MAG solid wire | G 42 5 M21/ C1 3Si - EN ISO 14341-A | M21-ArC-18 | DC + | H-L045 |  | 21.02.2014 |
| 37 | 479.14.0146ES-0028 | APL Production AS | S355J2 1.0577 | S355J2 1.0577 |  | 12,5 | 50 | 135 MAG solid wire | G42 5 M21/ C1 3Si -- DIN EN ISO 14341-A | M21-ArC-18 | DC + | PA |  |  |
| 38 | 473.14.0146ES-0028 | APL Production AS | S355J2 1.0577 | S355J2 1.0577 | 1,1 | 5 | 20 | 135 MAG solid wire | G42 5 M21/ C1 3Si DIN EN ISO 14341-A | M21-ArC-18 | DC + | PB |  | 21.02.2014 |
| 39 | 474.14.0146ES-0028 | APL Production AS | S355J2 1.0577 | S355J2 1.0577 | 1,1 | ≥5 |  | 135 MAG solid wire | G 42 5 C1/M21 3Si1 -- DIN EN ISO 14341-A | M21-ArC-18 | DC + | PB |  | 21.02.2014 |
| 40 | P-15-073 | APL Production AS | X5CrNiMo17-12-2 1.4401 | X5CrNiMo17-12-2 1.4401 | 8-8, 8-6, 8-5, 8-3, 8-2 | 3 | 12 | 135 MAG coldArc | G 19 9 L Si -- DIN EN ISO 14343-A | M12-ArC-2,5 | DC + |  |  |  |
| 41 | 166.08.306ES-0028 | APL Production AS | S235JR 1.0038 | S235JR 1.0038 | 1,1 | 2 | 5,8 | 141 TIG with welding consumable | W 46 5 / W3Si 1 -- DIN EN ISO 636-A | I1 | DC - | all |  | 25.08.2008 |
| 42 | 158.08.306ES-0028 | APL Production AS | S235JR 1.0038 | S235JR 1.0038 | 1.1 | 3 | 6 | 141 TIG with welding consumable | W 46 5 / W3Si 1 -- DIN EN ISO 636-A | I1 | DC - | H-L045 |  | 19.06.2008 |
| 43 | 01807 | APL Production AS | S235JR 1.0038 | S235JR 1.0038 | 1,1 | 3 | 12 | 141 TIG with welding consumable | W 46 5 3Si1 -- EN ISO 636 A | I1 | DC + | PA |  | 28.09.2007 |
| 45 | 160.08.306ES-0028 | APL Production AS | S355JR 1.0045 | S355JR 1.0045 | 1,1 | 3 | 9 | 141 TIG with welding consumable | W 46 5 3Si1 -- EN ISO 636 A | I1 | DC + |  |  | 19.06.2008 |
| 46 | P-16-007 | APL Production AS | S355JR 1.0045 | S355JR 1.0045 | 1,1 | 3 | 16 | 141 TIG with welding consumable | W 46 5 3Si1 -- EN ISO 636 A | I1 | DC - | PA |  |  |
| 47 | P-18-012 | APL Production AS | S355J2 1.0577 | S355J2 1.0577 | 1,1 | 3-50 | 3-12.6 | 141 TIG with welding consumable | W 46 5 3Si1 -- EN ISO 636 A | I1 | DC + | PB |  | 31.01.2018 |
| 48 | P-21-016.rev1 | APL Production AS | 16 Mo 3 1.5415 | 16 Mo 3 1.5415 | 1.1 | BW: 7,5-30 / 3,0-24 | FW:7,5-30/6-24 | 141 TIG with welding consumable | W MoSi -- DIN EN ISO 21952-A | I1 | DC - | PH |  |  |
| 49 | P-21-019 | APL Production AS | S355J2 1.0577 1.2 |  | 1,1 | BW: 2,1 to 6,0 | FW:6,0 to 24,0 / 2,1 to 6,0 | 141 TIG with welding consumable | W 46 5 3Si1 -- EN ISO 636 A | I1 | DC - | PH |  | 25.03.21 |


## 5. Основные материалы (79)

| ISO | № мат. | Группа | AISI | Описание |
|---|---|---|---|---|
| S235J0 | 1.0114 | 1.1 |  |  |
| S235J2 | 1.0117 | 1.1 |  |  |
| S235JR | 1.0038 | 1.1 |  | A 283 C - A 1011 Gr. 33 |
| S275J0 | 1.0143 | 1.1 |  |  |
| S275J2 | 1.0145 | 1.1 |  | A 633 Gr. A |
| S275JR | 1.0044 | 1.1 |  | A 1011 Gr. 40 |
| S275M | 1.8818 | 1.1 |  |  |
| S275ML | 1.8819 | 1.1 |  |  |
| S275N | 1.0490 | 1.1 |  | - |
| S275NL | 1.0491 | 1.1 |  | A 633 Gr. A |
| E295 | 1.0050 | 1.2 |  |  |
| E335 | 1.0060 | 1.2 |  |  |
| E360 | 1.0070 | 1.2 |  |  |
| S355J0 | 1.0553 | 1.2 |  |  |
| S355J2 | 1.0577 | 1.2 |  | A 573 Gr. 70 |
| S355JR | 1.0045 | 1.2 |  | A 678 Gr. A |
| S355K2 | 1.0596 | 1.2 |  |  |
| S355M | 1.8823 | 1.2 |  | A 572 Gr. 50 |
| S355N | 1.0545 | 1.2 |  | - |
| S355NL | 1.0546 | 1.2 |  | A 633 Gr. |
| S355ML | 1.8834 | 2.1 |  | A 633 Gr. C |
| S420M | 1.8825 | 2.1 |  | A 572 Gr. 60 |
| S420ML | 1.8836 | 2.1 |  | A 633 Gr. E |
| S460M | 1.8827 | 2.1 |  | A 572 Gr. 65 |
| S460ML | 1.8838 | 2.1 |  | A 572 Gr. 65 |
| 99,5 / 1050A | 3.0255 | 21 |  |  |
| S690QL | 1.8928 | 2.2 |  |  |
| S890QL | 1.8983 | 2.2 |  |  |
| S960QL | 1.8933 | 2.2 |  |  |
| AlMg1 / 5005 | 3.3315 | 22 |  |  |
| AlMg3 / 5754 | 3.3535 | 22 |  |  |
| AlMg4,5Mn0,7 / 5083 | 3.3547 | 22 |  |  |
| AlMg5 / 5056 A | 3.3555 | 22 |  |  |
| AlMgSiPb / 6012 | 3.0615 | 23 |  |  |
| AlSi1MgMn / 6082 | 3.2315 | 23 |  |  |
| AlSiMg / 6005A | 3.3210 | 23 |  |  |
| AlSiMg / 6060 | 3.3206 | 23 |  |  |
| AlZn4,5Mg1 / 7020 | 3.4335 | 23 |  |  |
| AlZn5,5MgCu / 7075 | 3.4365 | 23 |  |  |
| AlZn5Mg3Cu / 7022 | 3.4345 | 23 |  |  |
| AlCu4Mg1 / 2024 | 3.1355 | 25 |  |  |
| AlCu4MgSi / 2017A | 3.1325 | 25 |  |  |
| AlCu4PbMgMn / 2007 | 3.1645 | 25 |  |  |
| Cu6BiPb /2011 | 3.1655 | 26 |  |  |
| 10CrMo9-10 | 1.7380 |  |  |  |
| 13CrMo4-5 | 1.7335 |  |  | ASTM A182 |
| 16 Mo 3 | 1.5415 |  |  |  |
| 21CrMoNiV4-7 | 1.6981 |  |  |  |
| 25CrMo4 | 1.7218 |  | 4130 |  |
| 30CrMoV9 | 1.7707 |  |  |  |
| 30CrNiMo8 | 1.6580 |  | 4340 |  |
| 34CrNiMo6 | 1.6582 |  | 4340 |  |
| 42CrMo4 | 1.7225 |  | 4140 |  |
| C22.8 | 1.0460 |  |  | ASTM A105 |
| C45 | 1.0503 |  |  |  |
| X105CrMo17 | 1.4125 |  | 440C |  |
| X10CrAlSi7 | 1.4713 |  |  | SEW470 |
| X10CrMoVNb9-1 | 1.4903 |  |  | A128 (F91) |
| X12Cr13 | 1.4006 |  | 410 |  |
| X14CrMoS17 | 1.4104 |  | 430F |  |
| X15CrNiSi25-21 | 1.4841 |  | 314 |  |
| X17CrNi16-2 | 1.4057 |  | 431 |  |
| X20Cr13 | 1.4021 |  | 420A |  |
| X22CrMoV12-1 | 1.4923 |  |  |  |
| X29Cr13 | 1.4031 |  | 420 |  |
| X2CrNi18-9 | 1.4307 |  | 304L |  |
| X2CrNiMo18-14-3 | 1.4435 |  | 316L |  |
| X2CrNiMoN22-5-3 | 1.4462 |  |  | ASTM A182F51 |
| X30Cr13 | 1.4028 |  | 420F |  |
| X3CrNiMo13-4 | 1.4313 |  | CA 6-NM |  |
| X46Cr13 | 1.4034 |  | 420F |  |
| X5CrNi18-10 | 1.4301 |  | 304 |  |
| X5CrNiCuNb16-4 | 1.4542 |  | 630 |  |
| X5CrNiMo17-12-2 | 1.4401 |  | 316 |  |
| X6CrNiMoTi17-12-2 | 1.4571 |  | 316Ti |  |
| X6CrNiTi18-10 | 1.4541 |  | 321 |  |
| X8CrNi18-10 | 1.4878 |  | 321H |  |
| X8CrNiS18-9 | 1.4305 |  | 303 |  |
| X90CrMoV18 | 1.4112 |  | 440B |  |


## 6. Присадки (18) и газы (20)

| Название | Процесс | ISO | AWS | Материал | EWM | Производитель | Группа |
|---|---|---|---|---|---|---|---|
| Massivdrahtelektrode | 121 | S 19 9 3 L | AWS A-5.9 |  | SMA 316 | ewm | FM1 |
| Massivdrahtelektrode hochlegiert | 135 | G 19 9 L Si | AWS A-5.9 | 14.316 | SW 308 LSi | ewm | FM5 |
| Massivdrahtelektrode hochlegiert | 135 | G 22 9 3 LN | AWS A-5.9 |  | SW 2209 Duplex | ewm | FM5 |
| Massivdrahtelektrode hochlegiert | 135 | G 25 9 4 N L | AWS A-5.9 |  | SW 2594 SUPER DUPLEX | ewm | FM5 |
| Massivdrahtelektrode hochlegiert | 135 | G 23 12 L Si | AWS A-5.9 | 14.332 | SW 309 LSi | ewm | FM5 |
| Massivdrahtelektrode hochlegiert | 135 | G 19 12 3 L Si | AWS A-5.9 | 14.430 | SW 316 LSi | ewm | FM5 |
| Massivdrahtelektrode hochlegiert | 135 | S Ni 6625 (NiCr22Mo9Nb) | AWS A-5.14 | 24.831 | SW 625 | ewm | FM5 |
| Massivdrahtelektrode hochlegiert | 135 | G 20 25 5 Cu L | AWS A-5.9 | 14.539 | SW 904L | ewm | FM5 |
|  | 135 | G 42 4 M21 3Si1 | AWS A-5.18 | 15.125 | HTW-50 | Huatong | FM1 |
| 1.4430 | 141 | W 19 12 3 L Si | AWS A-5.9 | 14.430 | 316 LSi | westbrook | FM5 |
| 1.4462 | 141 | W 22 9 3 N L | AWS A-5.9 |  | Exaton 22.8.3.L | Esab | FM5 |
| 1.4316 | 141 | W 19 9 L Si | AWS A-5.9 | 14.316 | 308 LSi | Esab | FM5 |
| 1.4332 | 141 | W 23 12 L Si | AWS A-5.9 | 14.332 | 309 LSi | westbrook | FM5 |
| 2.4831 | 141 | S Ni 6625 (NiCr22Mo9Nb) | AWS A-5.14 | 24.831 | Sanicro 60 | westbrook | FM6 |
| 1.4519 | 141 | W 20 25 5 Cu L | AWS A-5.9 | 14.539 | 904L | westbrook | FM5 |
| 1.4501 | 141 | W 25 9 4 N L | AWS A-5.9 |  | 2594 SUPER DUPLEX | westbrook | FM5 |
| 1.5415 | 141 | W MoSi | AWS A-5.28 | 15.424 | 181CR | Elga | FM1 |
|  | 141 | W 46 5 3Si1 |  |  | ElgaTig 100 | Elga | FM1 |



| Тип | Название | ISO 14175 | Производитель |
|---|---|---|---|
| C1 |  |  |  |
| I1 |  |  |  |
| I3-ArHe-30 |  |  |  |
| I3-ArHe-50 |  |  |  |
| M12-ArC-2,5 |  |  |  |
| M21-ArC-18 |  |  |  |
| N5-NH-5..30 |  |  |  |
| R1-ArH-2..15 |  |  |  |
| R1-ArHeH-20/8 |  |  |  |
| R1-ArHeH-40/10 |  |  |  |
| Z-Ar+NO-0,03 |  |  |  |
| Z-ArC+NO-18/0,03 |  |  |  |
| Z-ArC+NO-2/0,03 |  |  |  |
| Z-ArC+NO-8/0,03 |  |  |  |
| Z-ArHe+NO-30/0,0 |  |  |  |
| Z-ArHeC-50/0,05 |  |  |  |
| Z-ArHeHC-30/2/0 |  |  |  |
| Z-ArHeNC-5/5/0,0 |  |  |  |
| Z-ArHeO-30/0,03 |  |  |  |
| Z-ArO-0,03 |  |  |  |


## 7. Как обратиться к базе снова
- **Источник:** архив `DB.zip` от Вероники (папка данных PostgreSQL 10 с Windows). Где он лежит у неё и используется ли
  программа EWM сейчас — **Не установлено** (спросить).
- **Открыть заново (Claude, Linux):** PostgreSQL 10.23 из npm `@embedded-postgres/linux-x64@10.23.0-beta.6`
  (+ symlink-и на версионные `.so`), запуск от отдельного пользователя, в копии `postgresql.conf` заменить
  `dynamic_shared_memory_type=windows` → `posix`:
  `pg_ctl -D <копия> -o "-c dynamic_shared_memory_type=posix -c listen_addresses='' -c unix_socket_directories=/tmp -c port=5499 -c hba_file=<trust hba>" start`,
  затем `psql -h /tmp -p 5499 -U postgres -d EWMWPS` (или `-d Xnet`).
  Рабочая копия в сессии Claude временная — при новой сессии Вероника снова прикладывает `DB.zip`.
- **Открыть у себя (Windows):** поставить PostgreSQL 10, остановить службу, указать папку данных из архива, войти pgAdmin
  под `postgres`.
- **Что можно взять в WEB ERP:** 25 WPS APL → `wps_journal`, материалы с группами, присадки, газы — справочники формы WPS.
  Решение о загрузке — за владельцем.
