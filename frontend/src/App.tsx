import React, { useState, useEffect } from 'react';
import { useRoomsStream } from './hooks/useRoomsStream';
import { StaffView } from './components/StaffView';
import { EstelaView } from './components/EstelaView';
import { ConsumptionModal } from './components/ConsumptionModal';
import { PlanillaPapelView } from './components/PlanillaPapelView';
import { CamarasView } from './components/CamarasView';

export const App: React.FC = () => {
  const {
    rooms,
    products,
    shifts,
    consumptions,
    selectedDate,
    setSelectedDate,
    todayDate,
    adjustStock,
    addProduct,
    addConsumptionToRoom,
    removeConsumptionFromRoom,
    updateRoomVehicle,
  } = useRoomsStream();

  const [activeModalRoomId, setActiveModalRoomId] = useState<number | null>(null);

  // Vista activa: 'principal' (grilla habitual de habitaciones) o 'planilla' (planilla en papel por turnos)
  const [activeView, setActiveView] = useState<'principal' | 'planilla' | 'camaras'>('planilla');

  const [isEstela, setIsEstela] = useState<boolean>(() => {
    const path = window.location.pathname.toLowerCase();
    const hash = window.location.hash.toLowerCase();
    const urlHasSecret = path.includes('estelaibarra147') || hash.includes('estelaibarra147');

    if (urlHasSecret) {
      try {
        localStorage.setItem('chezz_estela_authorized', 'true');
      } catch (e) { }
      return true;
    }

    // Si se abre desde el acceso directo instalado en el celular (modo standalone)
    const isStandalone = window.matchMedia('(display-mode: standalone)').matches ||
      (window.navigator as any).standalone === true;
    if (isStandalone) {
      try {
        if (localStorage.getItem('chezz_estela_authorized') === 'true') {
          return true;
        }
      } catch (e) { }
    }

    return false;
  });

  // Escuchar cambios de ruta o popstate
  useEffect(() => {
    const checkPath = () => {
      setActiveView('planilla');
      const path = window.location.pathname.toLowerCase();
      const hash = window.location.hash.toLowerCase();
      const urlHasSecret = path.includes('estelaibarra147') || hash.includes('estelaibarra147');
      if (urlHasSecret) {
        try {
          localStorage.setItem('chezz_estela_authorized', 'true');
        } catch (e) { }
        setIsEstela(true);
        return;
      }
      const isStandalone = window.matchMedia('(display-mode: standalone)').matches ||
        (window.navigator as any).standalone === true;
      if (isStandalone) {
        try {
          if (localStorage.getItem('chezz_estela_authorized') === 'true') {
            setIsEstela(true);
            return;
          }
        } catch (e) { }
      }
      setIsEstela(false);
    };

    window.addEventListener('popstate', checkPath);
    window.addEventListener('hashchange', checkPath);
    return () => {
      window.removeEventListener('popstate', checkPath);
      window.removeEventListener('hashchange', checkPath);
    };
  }, []);

  return (
    <div className="app-shell min-h-screen">
      {isEstela && activeView === 'camaras' ? (
        <CamarasView
          rooms={rooms}
          onSwitchToPlanilla={() => setActiveView('planilla')}
          selectedDate={selectedDate}
          todayDate={todayDate}
          onSelectDate={setSelectedDate}
          onSwitchToMainView={() => setActiveView('principal')}
        />
      ) : isEstela && activeView === 'planilla' ? (
        /* Vista Planilla en Papel por Turnos (Mañana, Tarde, Noche) */
        <PlanillaPapelView
          rooms={rooms}
          shifts={shifts}
          products={products}
          consumptions={consumptions}
          selectedDate={selectedDate}
          todayDate={todayDate}
          onSelectDate={setSelectedDate}
          onSwitchToMainView={() => setActiveView('principal')}
          onSwitchToCamaras={() => setActiveView('camaras')}
        />
      ) : (
        /* Vista Principal (por defecto) */
          <div>
            {isEstela ? (
              <EstelaView
                rooms={rooms}
                shifts={shifts}
                products={products}
                consumptions={consumptions}
                selectedDate={selectedDate}
                todayDate={todayDate}
                onSelectDate={setSelectedDate}
                onAdjustStock={adjustStock}
                onAddProduct={addProduct}
                onSwitchToPlanilla={() => setActiveView('planilla')}
                onSwitchToCamaras={() => setActiveView('camaras')}
              />
            ) : (
              <StaffView
                rooms={rooms}
                consumptions={consumptions}
                onOpenConsumption={(id) => setActiveModalRoomId(id)}
              />
            )}
          </div>
      )}

          {/* Modal de Carga de Consumo en Habitación Ocupada */}
          {activeModalRoomId !== null && (
            <ConsumptionModal
              roomId={activeModalRoomId}
              products={products}
              consumption={consumptions[activeModalRoomId]}
              currentVehicle={rooms.find((r) => r.id === activeModalRoomId)?.vehiculo || 'AUTO'}
              onClose={() => setActiveModalRoomId(null)}
              onAddItem={(productId) => addConsumptionToRoom(activeModalRoomId, productId)}
              onRemoveItem={(itemId, quantity) => removeConsumptionFromRoom(activeModalRoomId, itemId, quantity)}
              onUpdateVehicle={(vehicle) => updateRoomVehicle(activeModalRoomId, vehicle)}
            />
          )}
        </div>
      );
};
