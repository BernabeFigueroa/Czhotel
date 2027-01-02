-- Tablas del detector por cámaras. Solo agrega: no cambia ni borra nada de lo existente.

-- Habitaciones cuyo registro ya lo lleva la cámara. Las que no están acá siguen con el switch.
CREATE TABLE IF NOT EXISTS camara_habitaciones (
    habitacion_id INT PRIMARY KEY REFERENCES habitaciones(id) ON DELETE CASCADE,
    activa_desde TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Lo que detectó cada cámara. El id lo genera el detector y no cambia: reenviar no duplica.
CREATE TABLE IF NOT EXISTS camara_estadias (
    id UUID PRIMARY KEY,
    version INT NOT NULL,
    camara VARCHAR(50) NOT NULL,
    habitacion_id INT NOT NULL REFERENCES habitaciones(id) ON DELETE CASCADE,
    inicio TIMESTAMPTZ NOT NULL,
    inicio_incierto BOOLEAN NOT NULL,
    fin TIMESTAMPTZ NULL,
    fin_incierto BOOLEAN NOT NULL,
    segundos_sin_imagen INT NOT NULL,
    vehiculo VARCHAR(20) NULL,
    precio_base NUMERIC(10, 2) NOT NULL, -- tarifa vigente cuando se registró el inicio
    turno_id INT NULL UNIQUE REFERENCES turnos(id) ON DELETE SET NULL,
    recibida TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (fin IS NULL OR fin >= inicio)
);
CREATE INDEX IF NOT EXISTS idx_camara_estadias_habitacion ON camara_estadias(habitacion_id, inicio);

-- Persona vista en una cochera vacía: "a revisar".
CREATE TABLE IF NOT EXISTS camara_avisos (
    id UUID PRIMARY KEY,
    version INT NOT NULL,
    camara VARCHAR(50) NOT NULL,
    habitacion_id INT NOT NULL REFERENCES habitaciones(id) ON DELETE CASCADE,
    inicio TIMESTAMPTZ NOT NULL,
    fin TIMESTAMPTZ NOT NULL,
    estadia_id UUID NULL
);

-- Última señal de vida de cada cámara.
CREATE TABLE IF NOT EXISTS camara_latidos (
    camara VARCHAR(50) PRIMARY KEY,
    habitaciones INT[] NOT NULL,
    ultima_imagen TIMESTAMPTZ NULL,
    enviado TIMESTAMPTZ NOT NULL,
    recibido TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Aviso de cámara movida ('movida' o 'distinta'). Nulo si está en su lugar.
ALTER TABLE camara_latidos ADD COLUMN IF NOT EXISTS posicion VARCHAR(10) NULL;
ALTER TABLE camara_latidos ADD COLUMN IF NOT EXISTS posicion_desde TIMESTAMPTZ NULL;

-- Períodos en que cada cámara tuvo imagen. Sin imagen no se puede decir que algo no se detectó.
CREATE TABLE IF NOT EXISTS camara_cobertura (
    camara VARCHAR(50) NOT NULL,
    desde TIMESTAMPTZ NOT NULL,
    hasta TIMESTAMPTZ NOT NULL,
    habitaciones INT[] NOT NULL,
    PRIMARY KEY (camara, desde)
);

-- Vehículos que cruzaron las barreras (camara: ENTRADA o SALIDA): solo hora y tipo, sin fotos ni patentes.
CREATE TABLE IF NOT EXISTS camara_pasos (
    id UUID PRIMARY KEY,
    camara VARCHAR(50) NOT NULL,
    momento TIMESTAMPTZ NOT NULL,
    vehiculo VARCHAR(20) NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_camara_pasos_momento ON camara_pasos(momento);

-- Fotos de inicio y fin, solo de la cochera. Se borran solas a los 15 días.
CREATE TABLE IF NOT EXISTS camara_fotos (
    estadia_id UUID NOT NULL REFERENCES camara_estadias(id) ON DELETE CASCADE,
    cual VARCHAR(6) NOT NULL CHECK (cual IN ('inicio', 'fin')),
    tomada TIMESTAMPTZ NOT NULL,
    jpg BYTEA NOT NULL,
    PRIMARY KEY (estadia_id, cual)
);
CREATE INDEX IF NOT EXISTS idx_camara_fotos_tomada ON camara_fotos(tomada);

-- Foto de la persona vista en una cochera vacía. También se borra sola a los 15 días.
CREATE TABLE IF NOT EXISTS camara_fotos_avisos (
    aviso_id UUID PRIMARY KEY REFERENCES camara_avisos(id) ON DELETE CASCADE,
    tomada TIMESTAMPTZ NOT NULL,
    jpg BYTEA NOT NULL
);
