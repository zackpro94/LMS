/**
 * Auction Ethiopia LMS — Main JavaScript
 */
document.addEventListener('DOMContentLoaded', function () {
  var sidebar = document.getElementById('sidebar');
  var backdrop = document.getElementById('sidebar-backdrop');
  var themeToggle = document.getElementById('themeToggle');
  var collapseBtn = document.getElementById('sidebarCollapseBtn');

  // Dark Mode Toggle
  function initTheme() {
    var savedTheme = localStorage.getItem('theme');
    var prefersDark = window.matchMedia('(prefers-color-scheme: dark)').matches;
    
    if (savedTheme === 'dark' || (!savedTheme && prefersDark)) {
      document.documentElement.setAttribute('data-bs-theme', 'dark');
      if (themeToggle) {
        themeToggle.innerHTML = '<i class="bi bi-sun"></i>';
      }
    } else {
      document.documentElement.setAttribute('data-bs-theme', 'light');
      if (themeToggle) {
        themeToggle.innerHTML = '<i class="bi bi-moon"></i>';
      }
    }
  }

  function toggleTheme() {
    var currentTheme = document.documentElement.getAttribute('data-bs-theme');
    var newTheme = currentTheme === 'dark' ? 'light' : 'dark';
    
    document.documentElement.setAttribute('data-bs-theme', newTheme);
    localStorage.setItem('theme', newTheme);
    
    if (themeToggle) {
      themeToggle.innerHTML = newTheme === 'dark' ? '<i class="bi bi-sun"></i>' : '<i class="bi bi-moon"></i>';
    }
  }

  if (themeToggle) {
    themeToggle.addEventListener('click', toggleTheme);
  }

  initTheme();

  // ----- Sidebar Collapse/Expand (Desktop) -----
  function initSidebarCollapse() {
    if (!sidebar || !collapseBtn) return;

    // Restore saved state (only on desktop)
    if (window.innerWidth >= 992) {
      var isCollapsed = localStorage.getItem('sidebarCollapsed') === 'true';
      if (isCollapsed) {
        sidebar.classList.add('collapsed');
      }
      updateCollapseTitle();
    }

    collapseBtn.addEventListener('click', function () {
      sidebar.classList.toggle('collapsed');
      var nowCollapsed = sidebar.classList.contains('collapsed');
      localStorage.setItem('sidebarCollapsed', nowCollapsed);
      updateCollapseTitle();
    });

    // On window resize: remove collapsed class below desktop breakpoint
    window.addEventListener('resize', function () {
      if (window.innerWidth < 992) {
        sidebar.classList.remove('collapsed');
      } else {
        var isCollapsed = localStorage.getItem('sidebarCollapsed') === 'true';
        if (isCollapsed) {
          sidebar.classList.add('collapsed');
        }
      }
    });
  }

  function updateCollapseTitle() {
    if (!collapseBtn) return;
    var isCollapsed = sidebar.classList.contains('collapsed');
    collapseBtn.title = isCollapsed ? 'Expand sidebar' : 'Collapse sidebar';
  }

  initSidebarCollapse();

  // ----- Mobile Sidebar Toggle -----
  function closeSidebar() {
    if (sidebar) sidebar.classList.remove('show');
    if (backdrop) backdrop.classList.remove('show');
    document.body.classList.remove('sidebar-open');
  }

  function openSidebar() {
    if (sidebar) sidebar.classList.add('show');
    if (backdrop) backdrop.classList.add('show');
    document.body.classList.add('sidebar-open');
  }

  document.querySelectorAll('[data-sidebar-toggle]').forEach(function (button) {
    button.addEventListener('click', function () {
      if (sidebar && sidebar.classList.contains('show')) {
        closeSidebar();
      } else {
        openSidebar();
      }
    });
  });

  if (backdrop) {
    backdrop.addEventListener('click', closeSidebar);
  }

  document.querySelectorAll('.sidebar-nav-link, .sidebar-submenu-link').forEach(function (link) {
    link.addEventListener('click', function () {
      // A dropdown header (Old Archive, Admin Tools) only opens its list,
      // so keep the mobile sidebar open for it.
      if (link.getAttribute('data-bs-toggle') === 'collapse') return;
      if (window.innerWidth < 992) {
        closeSidebar();
      }
    });
  });

  // In the icon-only (collapsed) desktop sidebar, submenus are hidden.
  // Clicking a dropdown header there widens the sidebar and opens the list.
  document.querySelectorAll('.sidebar-nav-link[data-bs-toggle="collapse"]').forEach(function (toggle) {
    toggle.addEventListener('click', function (event) {
      if (!sidebar || !sidebar.classList.contains('collapsed')) return;
      event.preventDefault();
      event.stopPropagation();
      sidebar.classList.remove('collapsed');
      localStorage.setItem('sidebarCollapsed', 'false');
      updateCollapseTitle();
      var target = document.querySelector(toggle.getAttribute('href'));
      if (target && window.bootstrap) {
        bootstrap.Collapse.getOrCreateInstance(target, { toggle: false }).show();
      }
    });
  });

  document.querySelectorAll('.alert-dismissible').forEach(function (alert) {
    setTimeout(function () {
      var bsAlert = bootstrap.Alert.getOrCreateInstance(alert);
      bsAlert.close();
    }, 5000);
  });
});
