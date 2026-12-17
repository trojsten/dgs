# Publikovanie kola FKS

Príkazy spúšťaj v koreňovom priečinku DGS. Podľa [návodu na inštaláciu](install.md)
priprav nástroje na zostavenie HTML a prípadne aj PDF. V `source/seminar/FKS`
potrebuješ samostatný klon repozitára FKS s vetvami `master` a `web` na `origin`.
Na náhľad stačí prístup na čítanie. Na publikovanie potrebuješ právo zapisovať
do vetvy `web`.

## Náhľad a publikovanie

Argumenty sú ročník, časť (1 zimná, 2 letná) a kolo. Web synchronizuje ročníky od 41.

```bash
# Náhľad zadaní s výpisom zmien
./publish_fks.py 42 1 3 --diff

# Publikovať zadania s obrázkami
./publish_fks.py 42 1 3 --push

# Publikovať iba hotové vzoráky
./publish_fks.py 42 1 3 --solutions --push
```

Bez `--push` sa nič neodošle. Na obe časti naraz použi `--both`.
Prázdne vzoráky skript preskočí. Pri novom kole publikuj najprv zadania
alebo obe časti naraz.

Skript pred každým zostavením stiahne `origin/master` a `origin/web`
z repozitára FKS. Vypíše revízie a zostaví kolo v dočasnom adresári
pomocou miestneho DGS a Ninja. Nepoužije lokálne rozpracované zmeny FKS.
Ak sťahovanie alebo zostavenie zlyhá, skript nič neodošle.

Vo vetve `web` nahradí vybrané Markdown súbory HTML, upraví cesty obrázkov
a pridá použité obrázky a metadáta. Na fks.sk ich prenesie GitHub Actions
cez workflow **Sync**. Pred odoslaním skontroluj cez `--diff` najmä ručné
úpravy vo vetve `web`. Pracovné priečinky a lokálne vetvy zostanú nezmenené.

## PDF

S voľbou `--pdf` skript pridá PDF do rovnakého commitu ako vybrané texty.
Uloží ich priamo do priečinka kola vo vetve `web`, napríklad
`41/1/1/problems.pdf` a `41/1/1/solutions.pdf`. Na fks.sk ich nahrá
**Sync** cez token uložený v GitHub Actions. Lokálne stačí prístup do Gitu.

```bash
# Zadania s problems.pdf
./publish_fks.py 42 1 3 --pdf --push

# Vzoráky so solutions.pdf
./publish_fks.py 41 1 1 --solutions --pdf --push

# Náhľad vzorákov bez úlohy 5, prázdna úloha 7 sa preskočí automaticky
./publish_fks.py 42 1 2 --solutions --pdf --skip-solutions 5 --diff

# Náhľad oboch častí s oboma PDF
./publish_fks.py 41 1 1 --both --pdf --diff
```

Ak je `solution.md` prázdny alebo chýba, v `solutions.pdf` aj
`solutions-full.pdf` sa vynechá celá úloha vrátane nadpisu. Ostatné úlohy
si ponechajú pôvodné čísla. PDF zadaní zostane kompletné.

Voľbou `--skip-solutions 5 7` môžeš pri `--solutions` alebo `--both` vynechať
aj vyplnené vzoráky. Platí iba pre dané spustenie. Skript ich nezahrnie
do nového PDF a nezmení ich doterajšie HTML na webe. Pri tejto voľbe
s `--pdf` treba zostaviť nové PDF, preto vynechaj `--no-build`.
Ak nezostane žiadny vzorák, `--solutions` skončí bez publikovania
a `--both` publikuje len zadania.

Bez `--pdf` zostanú existujúce PDF nedotknuté. Pri pushi Sync nahrá iba pridané alebo zmenené
PDF. Ak zmeníš iba PDF priamo vo vetve `web`, texty úloh sa neodošlú.
Pri ručnom spustení Sync na vetve `web` sa synchronizujú všetky úlohy
aj dostupné PDF od 41. ročníka.

Ak nahratie zlyhá, zopakuj neúspešný beh **Sync** v GitHub Actions.
Ak sú súbory v Gite bez zmeny, skript nevytvorí nový commit.

## Lokálny build a kontrola

Na vytvorenie trvalých lokálnych súborov z pracovnej kópie FKS použi
`dgs-build`. Príklad pre aktuálnu vetvu `master` bez lokálnych zmien vo FKS.

```bash
git -C source/seminar/FKS pull --ff-only origin master
./dgs-build -j4 output/seminar/FKS/42/1/3/pages output/seminar/FKS/42/1/3/problems.pdf
```

Otvor `output/seminar/FKS/42/1/3/03/index.html` pre tretiu úlohu.
Lokálna stránka môže obsahovať aj riešenie. Na web skript posiela iba
vybrané texty z `build/seminar/FKS/42/1/3/NN/` spolu s obrázkami.

Voľba `--no-build` použije existujúce HTML a obrázky z `build/` a prípadné
PDF z `output/` bez overenia ich aktuálnosti. Metadáta aj zoznam úloh stále
číta zo stiahnutého `origin/master`.

Testy publikovania spustíš cez `uv run --locked pytest -q tests/test_publish_fks.py`.
