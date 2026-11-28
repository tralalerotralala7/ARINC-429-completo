# ARINC 429

Aplicación web Flask para administrar instrumentos aeronáuticos, validar envíos y codificar palabras ARINC 429 de 32 bits. Incluye envío de 4 bytes por puerto serial y reproducción opcional de audio.

## Instalación y ejecución

Requiere Python 3.10 o posterior.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python app.py
```

Abra <http://127.0.0.1:5000>. La base SQLite se crea como `arinc429.db` junto a `app.py`. Puede configurar otra ubicación con la variable de entorno `DATABASE_PATH` y el puerto serial inicial con `ARINC_SERIAL_PORT` (por ejemplo, `COM3`).

## Codificación y salidas

El label octal se limita a 8 bits y se invierte para su transmisión. La palabra asigna SDI `00`, SSM `11` y paridad impar. En rangos no negativos, el valor se escala al campo de datos positivo de 18 bits; si el rango admite negativos, el rango completo se escala linealmente al campo BNR firmado de 19 bits en complemento a dos. Las palabras ya guardadas no cambian al editar el instrumento.

El puerto serial se abre a 100000 baudios y recibe los cuatro bytes en orden little-endian. Si no está disponible, la interfaz informa el error y muestra el resultado simulado. La salida de audio es un tono de 440 Hz por 0,5 segundos, con amplitud normalizada respecto al rango del instrumento. El voltaje real depende del hardware de audio y no se calibra.
