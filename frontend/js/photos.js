        let photosOffset = 0;
        let photosFilter = 'all';
        let photosLoading = false;
        let photosItems = [];
        let photosViewerIndex = -1;
        let photosViewerZoom = 1;
        async function loadPhotos({ reset = false, refresh = false } = {}) {
            if (photosLoading) return;
            const grid = document.getElementById('photos-grid');
            const more = document.getElementById('photos-load-more');
            const count = document.getElementById('photos-count');
            if (reset) {
                photosOffset = 0;
                photosItems = [];
                grid.replaceChildren();
                grid.innerHTML = '<div class="photos-empty">Loading your library…</div>';
            }
            photosLoading = true;
            more.disabled = true;
            try {
                const query = new URLSearchParams({ offset: String(photosOffset), limit: '100', kind: photosFilter, refresh: String(refresh) });
                const response = await fetch(`/api/photos/assets?${query}`);
                const data = await response.json();
                if (!response.ok) throw new Error(data.detail || 'Could not load your library.');
                if (reset) grid.replaceChildren();
                if (!data.items?.length && reset) {
                    const empty = document.createElement('div');
                    empty.className = 'photos-empty';
                    empty.textContent = 'No photos or videos were found in Perfient Storage.';
                    grid.appendChild(empty);
                }
                for (const item of data.items || []) {
                    photosItems.push(item);
                    const tile = document.createElement('button');
                    tile.type = 'button';
                    tile.className = 'photos-tile';
                    tile.setAttribute('aria-label', `Open ${item.name}`);
                    const media = document.createElement(item.kind === 'video' ? 'video' : 'img');
                    if (item.kind === 'video') {
                        media.src = item.media_url;
                        media.muted = true;
                        media.preload = 'metadata';
                    } else {
                        media.src = item.thumbnail_url;
                        media.loading = 'lazy';
                        media.alt = item.name;
                    }
                    const name = document.createElement('span');
                    name.className = 'photos-tile-name';
                    name.textContent = item.name;
                    tile.append(media, name);
                    tile.addEventListener('click', () => openPhotosViewer(item));
                    grid.appendChild(tile);
                }
                photosOffset += data.items?.length || 0;
                more.hidden = !data.has_more;
                count.textContent = `${data.total.toLocaleString()} items in Perfient Storage`;
            } catch (error) {
                if (reset) {
                    grid.replaceChildren();
                    const empty = document.createElement('div');
                    empty.className = 'photos-empty';
                    empty.textContent = error.message;
                    grid.appendChild(empty);
                } else {
                    count.textContent = error.message;
                }
                more.hidden = true;
            } finally {
                photosLoading = false;
                more.disabled = false;
            }
        }

        function renderPhotosViewerItem() {
            const item = photosItems[photosViewerIndex];
            if (!item) return;
            photosViewerZoom = 1;
            const mediaHost = document.getElementById('photos-viewer-media');
            mediaHost.replaceChildren();
            mediaHost.style.setProperty('--photos-zoom', String(photosViewerZoom));
            document.getElementById('photos-zoom-reset').textContent = '100%';
            document.querySelector('.photos-viewer-zoom').hidden = item.kind === 'video';
            const media = document.createElement(item.kind === 'video' ? 'video' : 'img');
            media.src = item.media_url;
            if (item.kind === 'video') media.controls = true;
            else media.alt = item.name;
            mediaHost.appendChild(media);
            document.getElementById('photos-viewer-caption').textContent = `${item.name} · ${photosViewerIndex + 1} of ${photosItems.length}`;
            document.getElementById('photos-viewer-prev').disabled = photosViewerIndex <= 0;
            document.getElementById('photos-viewer-next').disabled = photosViewerIndex >= photosItems.length - 1
                && document.getElementById('photos-load-more').hidden;
        }

        function setPhotosViewerZoom(nextZoom) {
            photosViewerZoom = Math.min(4, Math.max(0.5, nextZoom));
            document.getElementById('photos-viewer-media').style.setProperty('--photos-zoom', String(photosViewerZoom));
            document.getElementById('photos-zoom-reset').textContent = `${Math.round(photosViewerZoom * 100)}%`;
        }

        function openPhotosViewer(item) {
            photosViewerIndex = photosItems.indexOf(item);
            renderPhotosViewerItem();
            document.getElementById('photos-viewer').showModal();
        }

        async function navigatePhotosViewer(direction) {
            const nextIndex = photosViewerIndex + direction;
            if (nextIndex < 0) return;
            if (nextIndex >= photosItems.length) {
                if (direction < 0 || document.getElementById('photos-load-more').hidden) return;
                await loadPhotos();
                if (nextIndex >= photosItems.length) return;
            }
            photosViewerIndex = nextIndex;
            renderPhotosViewerItem();
        }

        document.getElementById('photos-refresh').addEventListener('click', () => loadPhotos({ reset: true, refresh: true }));
        document.getElementById('photos-load-more').addEventListener('click', () => loadPhotos());
        document.getElementById('photos-viewer-close').addEventListener('click', () => document.getElementById('photos-viewer').close());
        document.getElementById('photos-viewer-prev').addEventListener('click', () => navigatePhotosViewer(-1));
        document.getElementById('photos-viewer-next').addEventListener('click', () => navigatePhotosViewer(1));
        document.getElementById('photos-zoom-in').addEventListener('click', () => setPhotosViewerZoom(photosViewerZoom + 0.25));
        document.getElementById('photos-zoom-out').addEventListener('click', () => setPhotosViewerZoom(photosViewerZoom - 0.25));
        document.getElementById('photos-zoom-reset').addEventListener('click', () => setPhotosViewerZoom(1));
        document.getElementById('photos-viewer').addEventListener('keydown', event => {
            if (event.key === 'ArrowLeft') { event.preventDefault(); navigatePhotosViewer(-1); }
            if (event.key === 'ArrowRight') { event.preventDefault(); navigatePhotosViewer(1); }
        });
        document.getElementById('photos-viewer').addEventListener('click', event => {
            if (event.target === event.currentTarget) event.currentTarget.close();
        });
        document.querySelectorAll('[data-photos-filter]').forEach(button => button.addEventListener('click', () => {
            photosFilter = button.dataset.photosFilter;
            document.querySelectorAll('[data-photos-filter]').forEach(filter => {
                const selected = filter === button;
                filter.classList.toggle('active', selected);
                filter.setAttribute('aria-pressed', String(selected));
            });
            loadPhotos({ reset: true });
        }));
        if (typeof window !== 'undefined') {
            window.loadPhotos = loadPhotos;
        }

