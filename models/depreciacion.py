"""Depreciación en línea recta de los bienes de Patrimonio.

Se cuenta por meses completos, desde el mes en que el bien empezó a usarse (o se compró) e incluyéndolo.
No se guarda ningún monto: todo se calcula con el costo, la fecha y la tasa vigentes.
"""
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from models.insumo import db
from models.patrimonio import PatBaja, PatBien, PatDepreciacion

CENTIMO = Decimal('0.01')


@dataclass
class ValorBien:
    """Valor de un bien al cierre de un mes."""
    bien: PatBien
    inicio: date
    tasa: Decimal
    costo: Decimal
    anterior: Decimal   # depreciación acumulada al cierre del año anterior
    ejercicio: Decimal  # depreciación de enero al mes consultado
    acumulada: Decimal
    libros: Decimal


def mes_siguiente(mes):
    """Primer día del mes que sigue."""
    return date(mes.year + mes.month // 12, mes.month % 12 + 1, 1)


def costo_minimo():
    ajuste = PatDepreciacion.query.first()
    return ajuste.minimo if ajuste else Decimal(0)


def motivo_sin_calculo(bien, minimo):
    """Por qué no se puede depreciar un bien, o None si tiene todo lo necesario."""
    if bien.costo is None:
        return 'sin costo registrado'
    if bien.inicio_depreciacion is None:
        return 'sin fecha de compra ni de uso'
    if bien.costo < minimo:
        return 'por debajo del costo mínimo'
    if bien.categoria.tasa is None:
        return 'con una categoría sin tasa'
    return None


def acumulada_al_mes(costo, tasa, inicio, mes):
    meses = max((mes.year - inicio.year) * 12 + mes.month - inicio.month + 1, 0)
    return min(costo, (costo * tasa * meses / 1200).quantize(CENTIMO, ROUND_HALF_UP))


def valor_al_mes(bien, mes):
    """El bien debe tener costo, fecha y tasa: ver motivo_sin_calculo."""
    costo, tasa, inicio = bien.costo, bien.categoria.tasa, bien.inicio_depreciacion
    acumulada = acumulada_al_mes(costo, tasa, inicio, mes)
    anterior = acumulada_al_mes(costo, tasa, inicio, date(mes.year - 1, 12, 1))
    return ValorBien(bien=bien, inicio=inicio, tasa=tasa, costo=costo, anterior=anterior,
                     ejercicio=acumulada - anterior, acumulada=acumulada, libros=costo - acumulada)


def valores_al_mes(consulta, mes):
    """Bienes de la consulta que la empresa tenía al cierre del mes. Devuelve (valores, {motivo: cantidad}).

    Un bien dado de baja después de ese mes sí cuenta, para que un reporte pasado no cambie con las bajas nuevas.
    """
    siguiente, minimo = mes_siguiente(mes), costo_minimo()
    bajas = {bien_id: fecha.date() for bien_id, fecha in db.session.query(PatBaja.bien_id, PatBaja.fecha_resolucion)
             .filter(PatBaja.estado == 'aprobada')}
    valores, sin_calculo = [], {}
    for bien in consulta:
        if bien.situacion == 'baja' and bajas.get(bien.id, date.min) < siguiente:
            continue
        if bien.inicio_depreciacion and bien.inicio_depreciacion >= siguiente:
            continue  # todavía no se tenía o no se usaba
        motivo = motivo_sin_calculo(bien, minimo)
        if motivo:
            sin_calculo[motivo] = sin_calculo.get(motivo, 0) + 1
        else:
            valores.append(valor_al_mes(bien, mes))
    return valores, sin_calculo


def valor_actual(bien):
    """Para la ficha: (mes, ValorBien o None, motivo). Un bien dado de baja queda en el mes de su baja."""
    mes = date.today().replace(day=1)
    if bien.situacion == 'baja':
        baja = PatBaja.query.filter_by(bien_id=bien.id, estado='aprobada').order_by(PatBaja.id.desc()).first()
        if baja and baja.fecha_resolucion:
            mes = baja.fecha_resolucion.date().replace(day=1)
    motivo = motivo_sin_calculo(bien, costo_minimo())
    return mes, None if motivo else valor_al_mes(bien, mes), motivo
