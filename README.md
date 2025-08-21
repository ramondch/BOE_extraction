# BOE-FEV Harvest (fotovoltaica, eólica y baterías)


MVP para recolectar publicaciones del **BOE** (nacional) y base extensible para **autonómicos/provinciales** via RSS/API. 
Filtra por FEV (fotovoltaica, eólica y baterías), deduplica y descarga PDFs.


## Requisitos
- Python 3.11+
- (Opcional) Docker 24+


## Instalación
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt