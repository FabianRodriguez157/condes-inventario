/* Lectura de códigos de barras y QR con la cámara, usando el lector que trae el navegador (BarcodeDetector).
 * Funciona en Chrome y Edge para Android, y en Chrome para PC con cámara. Necesita HTTPS (o localhost).
 * Uso: Escaner.abrir(texto => { ... })  — se cierra solo al leer el primer código.
 *      Escaner.abrir(async texto => 'mensaje', { seguir: true })  — sigue leyendo y muestra el mensaje de cada código.
 */
(function () {
    function motivo() {
        if (!window.isSecureContext) return 'La cámara solo se puede usar si el sistema abre con https://.';
        if (!('BarcodeDetector' in window)) return 'Este navegador no lee códigos con la cámara. Usa Chrome en Android.';
        if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) return 'Este navegador no permite usar la cámara.';
        return '';
    }

    let abierto = null;

    function cerrar() {
        if (!abierto) return;
        const a = abierto;
        abierto = null;
        clearTimeout(a.temporizador);
        if (a.stream) a.stream.getTracks().forEach(t => t.stop());
        document.removeEventListener('keydown', a.teclas);
        a.capa.remove();
        document.body.style.overflow = '';
        if (a.foco) a.foco.focus();
    }

    async function abrir(alLeer, opciones) {
        const seguir = !!(opciones && opciones.seguir);
        if (abierto || motivo()) return;
        const capa = document.createElement('div');
        capa.setAttribute('role', 'dialog');
        capa.setAttribute('aria-modal', 'true');
        capa.setAttribute('aria-label', 'Escanear código');
        capa.style.cssText = 'position:fixed;inset:0;z-index:2000;background:#000;display:flex;flex-direction:column;';
        capa.innerHTML =
            '<div style="position:relative;flex:1;overflow:hidden">' +
            '  <video playsinline muted style="width:100%;height:100%;object-fit:cover"></video>' +
            '  <div style="position:absolute;left:10%;right:10%;top:30%;bottom:30%;border:3px solid rgba(255,255,255,.85);border-radius:12px;box-shadow:0 0 0 100vmax rgba(0,0,0,.35)"></div>' +
            '</div>' +
            '<div style="padding:1rem;text-align:center;color:#fff">' +
            '  <div data-estado class="mb-3">Abriendo la cámara…</div>' +
            '  <button type="button" class="btn btn-light btn-lg w-100" data-cerrar style="max-width:420px">' + (seguir ? 'Terminar' : 'Cancelar') + '</button>' +
            '</div>';
        document.body.appendChild(capa);
        document.body.style.overflow = 'hidden';
        const estado = capa.querySelector('[data-estado]');
        const video = capa.querySelector('video');
        const teclas = ev => { if (ev.key === 'Escape') cerrar(); };
        abierto = { capa, teclas, foco: document.activeElement };
        const sesion = abierto;
        document.addEventListener('keydown', teclas);
        capa.querySelector('[data-cerrar]').addEventListener('click', cerrar);
        capa.querySelector('[data-cerrar]').focus();

        try {
            const formatos = await BarcodeDetector.getSupportedFormats();
            const detector = new BarcodeDetector(formatos.length ? { formats: formatos } : undefined);
            const stream = await navigator.mediaDevices.getUserMedia({
                video: { facingMode: { ideal: 'environment' }, width: { ideal: 1280 }, height: { ideal: 720 } },
                audio: false,
            });
            if (abierto !== sesion) { stream.getTracks().forEach(t => t.stop()); return; }
            sesion.stream = stream;
            video.srcObject = stream;
            await video.play();
            estado.textContent = 'Apunta al código de barras o QR';
            let anterior = '', hasta = 0;  // en modo seguido, no repite el código que sigue frente a la cámara
            const buscar = async () => {
                if (abierto !== sesion) return;
                try {
                    const leidos = await detector.detect(video);
                    const texto = leidos.length ? (leidos[0].rawValue || '').trim() : '';
                    if (texto && seguir) {
                        if (texto !== anterior || Date.now() > hasta) {
                            if (navigator.vibrate) navigator.vibrate(80);
                            estado.textContent = 'Guardando…';
                            const mensaje = await alLeer(texto);
                            if (abierto !== sesion) return;
                            estado.textContent = mensaje || 'Apunta al siguiente código';
                        }
                        anterior = texto;
                        hasta = Date.now() + 3000;
                    } else if (texto) {
                        if (navigator.vibrate) navigator.vibrate(80);
                        cerrar();
                        alLeer(texto);
                        return;
                    }
                } catch (e) { /* cuadro sin imagen todavía */ }
                sesion.temporizador = setTimeout(buscar, 150);
            };
            buscar();
        } catch (e) {
            if (abierto !== sesion) return;
            estado.textContent = e && e.name === 'NotAllowedError'
                ? 'No se dio permiso para usar la cámara. Actívalo en la configuración del navegador.'
                : 'No se pudo abrir la cámara.';
        }
    }

    window.addEventListener('pagehide', cerrar);
    window.Escaner = { disponible: () => !motivo(), motivo, abrir, cerrar };
})();
