# Aplicaciones para convertir un PDF con un diagrama en un netlist

**No hay todavía una aplicación “universal” y fiable tipo subir PDF → netlist correcto** para cualquier diagrama. Depende mucho de si el PDF contiene un **esquemático electrónico claro**, si es **vectorial** o escaneado, y de qué netlist quieres: **SPICE, KiCad, Verilog, EDIF, PCB netlist**, etc.

## Opciones cercanas

### 1. SINA

Es probablemente lo más alineado con esta necesidad: convierte **imágenes de esquemáticos de circuitos a netlists compatibles con SPICE** usando detección de componentes, conectividad y OCR.

El paper lo presenta como open source y reporta una precisión global del **96,47%** en sus experimentos, aunque eso no garantiza el mismo rendimiento con PDFs reales variados.

Fuente: [SINA: Schematic Image to Netlist Conversion using Vision-Language Models](https://arxiv.org/html/2601.22114v1)

---

### 2. Netlistify

Proyecto open source orientado a interpretación end-to-end de esquemáticos y reconstrucción de netlists. Incluye scripts de preprocesado, datasets sintéticos y modelos preentrenados.

Puede ser útil si puedes convertir el PDF a imagen y probar el pipeline.

Fuente: [Netlistify en GitHub](https://github.com/NYCU-AI-EDA/Netlistify)

---

### 3. Image2Netlist / Image-to-Netlist pipelines

Hay repositorios de investigación como **Image2Netlist** que extraen layouts de imágenes y generan netlists, pero suelen ser prototipos o notebooks, no productos pulidos.

Fuente: [Image2Netlist en GitHub](https://github.com/Wfdo97/Image2Netlist)

---

### 4. Herramientas EDA comerciales o semicomerciales

Existen herramientas potentes para visualizar o depurar netlists, como **SpiceVision PRO**, pero normalmente resuelven el problema inverso: **netlist → esquemático**, no **PDF/imagen → netlist**.

Fuente: [SpiceVision PRO](https://www.concept.de/SpiceVision.html)

---

## Recomendación práctica

Convierte primero el PDF a una imagen de alta resolución, por ejemplo **PNG a 300–600 dpi**, y prueba con **SINA** o **Netlistify**.

Después, valida el netlist manualmente en alguna herramienta como:

- LTspice
- ngspice
- KiCad
- Otra herramienta EDA compatible con el tipo de netlist generado

Para circuitos sencillos puede funcionar bastante bien. Para esquemáticos industriales, símbolos personalizados, etiquetas de red implícitas, buses o jerarquía, probablemente necesitará revisión humana.

## Mejor alternativa si el PDF viene de una herramienta EDA

Si el PDF viene de una herramienta de diseño electrónico, lo ideal no es usar OCR. Lo mejor es conseguir el **fichero fuente** del esquemático, por ejemplo:

- `.kicad_sch`
- `.asc`
- `.dsn`
- `.schdoc`
- Otros formatos nativos de la herramienta EDA

Desde esos archivos sí se puede exportar el netlist de forma mucho más fiable.