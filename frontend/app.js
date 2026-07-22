// -----------------------------------------------------------------------------
// © 2026 Artalor
// Artalor Project — All rights reserved.
// Licensed for personal and educational use only.
// Commercial use or redistribution prohibited.
// See LICENSE.md for full terms.
// -----------------------------------------------------------------------------

// Accessibility: honor the OS "reduce motion" preference. When the user has
// requested reduced motion we skip the animated particle field entirely (the
// canvas is decorative) rather than running a full physics animation.
var _prefersReducedMotion = window.matchMedia
    && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

if (_prefersReducedMotion) {
    var _pjsEl = document.getElementById('particles-js');
    if (_pjsEl) _pjsEl.style.display = 'none';
} else {
particlesJS('particles-js', {
  "particles": {
    "number": {
      "value": 80,
      "density": {
        "enable": true,
        "value_area": 800
      }
    },
    "color": {
      "value": "#ffffff"
    },
    "shape": {
      "type": "circle",
      "stroke": {
        "width": 0,
        "color": "#000000"
      }
    },
    "opacity": {
      "value": 0.5,
      "random": false,
      "anim": {
        "enable": false,
        "speed": 1,
        "opacity_min": 0.1,
        "sync": false
      }
    },
    "size": {
      "value": 3,
      "random": true,
      "anim": {
        "enable": false,
        "speed": 40,
        "size_min": 0.1,
        "sync": false
      }
    },
    "line_linked": {
      "enable": true,
      "distance": 150,
      "color": "#ffffff",
      "opacity": 0.4,
      "width": 1
    },
    "move": {
      "enable": true,
      "speed": 6,
      "direction": "none",
      "random": false,
      "straight": false,
      "out_mode": "out",
      "bounce": false,
      "attract": {
        "enable": false,
        "rotateX": 600,
        "rotateY": 1200
      }
    }
  },
  "interactivity": {
    "detect_on": "window",
    "events": {
      "onhover": {
        "enable": true,
        "mode": "repulse"
      },
      "onclick": {
        "enable": true,
        "mode": 'push'
      },
      "resize": true
    },
    "modes": {
      "grab": {
        "distance": 400,
        "line_linked": {
          "opacity": 1
        }
      },
      "bubble": {
        "distance": 400,
        "size": 40,
        "duration": 2,
        "opacity": 8,
        "speed": 3
      },
      "repulse": {
        "distance": 200,
        "duration": 0.4
      },
      "push": {
        "particles_nb": 4
      },
      "remove": {
        "particles_nb": 2
      }
    }
  },
  "retina_detect": true
});
} // end else (reduced-motion guard)

// Since canvas has pointer-events: none for scrolling, we need to manually
// feed mouse position to particles.js for interactivity to work
window.addEventListener('mousemove', function(e) {
    if (window.pJSDom && window.pJSDom[0] && window.pJSDom[0].pJS) {
        var pJS = window.pJSDom[0].pJS;
        pJS.interactivity.mouse.pos_x = e.clientX;
        pJS.interactivity.mouse.pos_y = e.clientY;
        pJS.interactivity.status = 'mousemove';
    }
});

window.addEventListener('mouseleave', function() {
    if (window.pJSDom && window.pJSDom[0] && window.pJSDom[0].pJS) {
        var pJS = window.pJSDom[0].pJS;
        pJS.interactivity.mouse.pos_x = null;
        pJS.interactivity.mouse.pos_y = null;
        pJS.interactivity.status = 'mouseleave';
    }
});

window.addEventListener('click', function(e) {
    if (window.pJSDom && window.pJSDom[0] && window.pJSDom[0].pJS) {
        var pJS = window.pJSDom[0].pJS;
        pJS.interactivity.mouse.pos_x = e.clientX;
        pJS.interactivity.mouse.pos_y = e.clientY;
        pJS.interactivity.mouse.click_pos_x = e.clientX;
        pJS.interactivity.mouse.click_pos_y = e.clientY;
        pJS.interactivity.mouse.click_time = new Date().getTime();
        
        // Trigger push mode manually
        if (pJS.interactivity.events.onclick.enable && pJS.interactivity.events.onclick.mode === 'push') {
            pJS.fn.modes.pushParticles(pJS.interactivity.modes.push.particles_nb, pJS.interactivity.mouse);
        }
    }
});
