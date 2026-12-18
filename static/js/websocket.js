// WebSocket client for real-time notifications
class WebSocketClient {
    constructor() {
        this.socket = null;
        this.reconnectAttempts = 0;
        this.maxReconnectAttempts = 5;
        this.reconnectDelay = 3000;
        this.isConnected = false;
    }

    connect() {
        const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
        const host = window.location.host;
        const wsUrl = `${protocol}//${host}/ws/notifications/`;

        this.socket = new WebSocket(wsUrl);

        this.socket.onopen = () => {
            console.log('WebSocket connected');
            this.isConnected = true;
            this.reconnectAttempts = 0;
        };

        this.socket.onmessage = (event) => {
            const data = JSON.parse(event.data);
            this.handleMessage(data);
        };

        this.socket.onclose = (event) => {
            console.log('WebSocket disconnected');
            this.isConnected = false;
            this.attemptReconnect();
        };

        this.socket.onerror = (error) => {
            console.error('WebSocket error:', error);
        };
    }

    attemptReconnect() {
        if (this.reconnectAttempts < this.maxReconnectAttempts) {
            this.reconnectAttempts++;
            console.log(`Attempting to reconnect (${this.reconnectAttempts}/${this.maxReconnectAttempts})...`);
            setTimeout(() => this.connect(), this.reconnectDelay);
        }
    }

    handleMessage(data) {
        if (data.type === 'notification') {
            this.handleNotification(data.notification);
        } else if (data.type === 'letter_update') {
            this.handleLetterUpdate(data.letter);
        }
    }

    handleNotification(notification) {
        // Let the bell menu (static/js/notifications.js) refresh its count, list and sound
        document.dispatchEvent(new CustomEvent('lms:notification', { detail: notification }));
        this.showToast(notification);
    }

    handleLetterUpdate(letter) {
        // Refresh letter list if on letter list page
        if (window.location.pathname === '/letters/' || window.location.pathname === '/') {
            // Reload the page or update the list dynamically
            window.location.reload();
        }
    }

    showToast(notification) {
        let container = document.querySelector('.notif-toast-container');
        if (!container) {
            container = document.createElement('div');
            container.className = 'toast-container notif-toast-container position-fixed bottom-0 end-0 p-3';
            document.body.appendChild(container);
        }
        // Keep at most three pop-ups on screen
        while (container.children.length >= 3) {
            container.firstElementChild.remove();
        }

        const color = /^[a-z]+$/.test(notification.color || '') ? notification.color : 'primary';
        const icon = /^bi-[\w-]+$/.test(notification.icon || '') ? notification.icon : 'bi-bell';
        const toast = document.createElement('div');
        toast.className = 'toast notif-toast';
        toast.setAttribute('role', 'alert');
        toast.setAttribute('aria-live', 'assertive');
        toast.setAttribute('aria-atomic', 'true');
        toast.innerHTML = `
            <div class="d-flex gap-3 p-3">
                <div class="notif-item-icon bg-${color}-subtle text-${color}"><i class="bi ${icon}"></i></div>
                <div class="flex-grow-1 min-w-0">
                    <div class="d-flex justify-content-between align-items-start gap-2">
                        <strong class="notif-toast-title" data-title></strong>
                        <button type="button" class="btn-close btn-close-sm" data-bs-dismiss="toast" aria-label="Close"></button>
                    </div>
                    <div class="notif-toast-message" data-message></div>
                    <div class="d-flex align-items-center justify-content-between mt-2 gap-2">
                        <small class="text-muted" data-meta></small>
                        <a class="btn btn-sm btn-primary py-0 px-2" data-open>Open</a>
                    </div>
                </div>
            </div>`;
        // Plain text only: titles and messages carry user-typed notes and subjects.
        toast.querySelector('[data-title]').textContent = notification.title || '';
        toast.querySelector('[data-message]').textContent = notification.message || '';
        toast.querySelector('[data-meta]').textContent =
            [notification.type_label, notification.letter_ref].filter(Boolean).join(' · ');
        const open = toast.querySelector('[data-open]');
        if (notification.url) {
            open.href = notification.url;
        } else if (notification.related_letter_id) {
            open.href = `/letters/${encodeURIComponent(notification.related_letter_id)}/`;
        } else {
            open.remove();
        }
        container.appendChild(toast);

        const bsToast = new bootstrap.Toast(toast, { delay: 8000 });
        toast.addEventListener('hidden.bs.toast', () => toast.remove());
        bsToast.show();
    }

    disconnect() {
        if (this.socket) {
            this.socket.close();
        }
    }
}

// Initialize WebSocket when DOM is ready
document.addEventListener('DOMContentLoaded', () => {
    if (typeof bootstrap !== 'undefined') {
        window.wsClient = new WebSocketClient();
        window.wsClient.connect();
    }
});

// Disconnect WebSocket when page is unloaded
window.addEventListener('beforeunload', () => {
    if (window.wsClient) {
        window.wsClient.disconnect();
    }
});
