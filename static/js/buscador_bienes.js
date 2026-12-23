/* Sugerencias de bienes mientras se escribe el nombre, la marca, el modelo, la serie o el código.
 * Uso: BuscadorBienes.conectar(campo, '/patrimonio/entregas/buscar', bien => { ... })
 * La dirección recibe ?q=texto y devuelve una lista de bienes. Con ↑ ↓ se elige y con Enter se agrega;
 * si no hay ninguna sugerencia marcada, Enter sigue haciendo lo de siempre (buscar el código exacto).
 */
(function () {
    function conectar(campo, url, alElegir) {
        const caja = document.createElement('div');
        caja.className = 'list-group shadow position-absolute d-none';
        caja.style.zIndex = 1056;
        caja.setAttribute('role', 'listbox');
        const contenedor = campo.closest('.input-group') || campo;
        contenedor.parentNode.style.position = 'relative';
        contenedor.after(caja);
        let lista = [], marcada = -1, pedido = 0, espera;

        function cerrar() { caja.classList.add('d-none'); marcada = -1; }

        function marcar(i) {
            marcada = i;
            [...caja.children].forEach((b, j) => b.classList.toggle('active', j === i));
        }

        function elegir(i) {
            const b = lista[i];
            cerrar();
            campo.value = '';
            alElegir(b);
            campo.focus();
        }

        function mostrar(bienes) {
            lista = bienes;
            caja.replaceChildren();
            bienes.forEach((b, i) => {
                const op = document.createElement('button');
                op.type = 'button';
                op.className = 'list-group-item list-group-item-action py-2';
                op.setAttribute('role', 'option');
                const linea = document.createElement('div');
                const codigo = document.createElement('strong');
                codigo.textContent = b.codigo;
                linea.append(codigo, ' · ' + b.nombre);
                const extra = document.createElement('div');
                extra.className = 'small text-muted';
                extra.textContent = [b.detalle, b.serie && ('Serie ' + b.serie), b.ubicacion].filter(Boolean).join(' · ');
                op.append(linea, extra);
                op.addEventListener('mousedown', ev => ev.preventDefault());  // que el campo no pierda el foco
                op.addEventListener('click', () => elegir(i));
                caja.appendChild(op);
            });
            if (!bienes.length && campo.value.trim().length >= 2) {
                const nada = document.createElement('div');
                nada.className = 'list-group-item small text-muted';
                nada.textContent = 'Ningún bien disponible coincide.';
                caja.appendChild(nada);
            }
            // Del mismo ancho y justo debajo del campo, sin salirse de la pantalla en celular
            caja.style.left = contenedor.offsetLeft + 'px';
            caja.style.width = contenedor.offsetWidth + 'px';
            caja.classList.toggle('d-none', !caja.children.length);
            marcada = -1;
        }

        async function consultar() {
            const texto = campo.value.trim(), n = ++pedido;
            if (texto.length < 2) { cerrar(); return; }
            try {
                const r = await fetch(url + (url.includes('?') ? '&' : '?') + 'q=' + encodeURIComponent(texto));
                const datos = await r.json();
                if (n === pedido && r.ok) mostrar(datos);
            } catch (e) { /* sin conexión: se queda la búsqueda por código */ }
        }

        campo.setAttribute('autocomplete', 'off');
        campo.addEventListener('input', () => { clearTimeout(espera); espera = setTimeout(consultar, 250); });
        campo.addEventListener('keydown', ev => {
            if (caja.classList.contains('d-none')) return;
            const n = lista.length;
            if (ev.key === 'ArrowDown' && n) { ev.preventDefault(); marcar((marcada + 1) % n); }
            else if (ev.key === 'ArrowUp' && n) { ev.preventDefault(); marcar((marcada - 1 + n) % n); }
            else if (ev.key === 'Escape') cerrar();
            else if (ev.key === 'Enter' && marcada >= 0) { ev.preventDefault(); ev.stopImmediatePropagation(); elegir(marcada); }
            else if (ev.key === 'Enter') cerrar();
        });
        campo.addEventListener('blur', () => setTimeout(cerrar, 150));
    }

    window.BuscadorBienes = { conectar };
})();
