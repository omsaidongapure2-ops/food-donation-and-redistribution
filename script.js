
document.addEventListener("DOMContentLoaded", () => {
    // --------------------------------------------------
    // 1. DONOR: CAPTURE PICKUP GPS LOCATION
    // --------------------------------------------------
    const pickupButton = document.getElementById("locate-pickup");

    if (pickupButton) {
        pickupButton.addEventListener("click", () => {
            const result = document.getElementById("pickup-result");
            const latInput = document.querySelector('[name="pickup_lat"]');
            const lngInput = document.querySelector('[name="pickup_lng"]');

            if (!navigator.geolocation) {
                if (result) result.textContent = "GPS is not supported by this browser.";
                return;
            }

            if (result) result.textContent = "Getting your location...";

            navigator.geolocation.getCurrentPosition(
                (position) => {
                    const lat = position.coords.latitude;
                    const lng = position.coords.longitude;

                    if (latInput) latInput.value = lat;
                    if (lngInput) lngInput.value = lng;

                    if (result) {
                        result.textContent = `Location captured: ${lat.toFixed(6)}, ${lng.toFixed(6)}`;
                    }
                },
                (error) => {
                    if (result) result.textContent = `Unable to get location: ${error.message}`;
                },
                { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 }
            );
        });
    }

    // --------------------------------------------------
    // 2. NGO: FIND RECEIVER LOCATION FROM ADDRESS
    // --------------------------------------------------
    document.querySelectorAll(".geocode-button").forEach((button) => {
        button.addEventListener("click", async () => {
            const form = button.closest("form");
            if (!form) return;

            const address = form.querySelector('[name="receiver_address"]')?.value.trim();
            const city = form.querySelector('[name="receiver_city"]')?.value.trim();
            const pincode = form.querySelector('[name="receiver_pincode"]')?.value.trim();

            const latInput = form.querySelector('[name="receiver_lat"]');
            const lngInput = form.querySelector('[name="receiver_lng"]');
            const result = form.querySelector(".geocode-result");

            if (!address || !city || !pincode) {
                if (result) result.textContent = "Enter receiver address, city and pincode first.";
                return;
            }

            if (result) result.textContent = "Finding receiver location...";
            button.disabled = true;

            try {
                const query = `${address}, ${city}, ${pincode}, India`;
                const url = `https://nominatim.openstreetmap.org/search?format=jsonv2&limit=1&q=${encodeURIComponent(query)}`;

                const response = await fetch(url, {
                    headers: { "Accept": "application/json" }
                });

                if (!response.ok) {
                    throw new Error("Location service is unavailable.");
                }

                const locations = await response.json();

                if (!locations.length) {
                    throw new Error("Address not found. Please check the address.");
                }

                latInput.value = locations[0].lat;
                lngInput.value = locations[0].lon;

                if (result) {
                    result.textContent = "Receiver location found successfully.";
                }
            } catch (error) {
                if (result) result.textContent = error.message;
            } finally {
                button.disabled = false;
            }
        });
    });

    // --------------------------------------------------
    // 3. DONOR: RAZORPAY PAYMENT
    // --------------------------------------------------
    document.querySelectorAll("[data-pay-donation]").forEach((button) => {
        button.addEventListener("click", async () => {
            const donationId = button.dataset.payDonation;
            const key = window.FOOD_BRIDGE_RAZORPAY_KEY;

            if (!key) {
                alert("Razorpay key is missing. Check your .env and base.html.");
                return;
            }

            if (typeof Razorpay === "undefined") {
                alert("Razorpay checkout could not be loaded. Refresh the page.");
                return;
            }

            button.disabled = true;
            button.textContent = "Preparing payment...";

            try {
                const orderResponse = await fetch(`/payment/order/${donationId}`, {
                    method: "POST",
                    headers: { "Content-Type": "application/json" }
                });

                const order = await orderResponse.json();

                if (!orderResponse.ok || !order.order_id) {
                    throw new Error(order.error || "Could not create payment order.");
                }

                const checkout = new Razorpay({
                    key: key,
                    amount: order.amount,
                    currency: order.currency || "INR",
                    name: "Food Bridge",
                    description: "Food transportation charge",
                    order_id: order.order_id,

                    handler: async (payment) => {
                        try {
                            const verifyResponse = await fetch("/payment/verify", {
                                method: "POST",
                                headers: { "Content-Type": "application/json" },
                                body: JSON.stringify({
                                    donation_id: donationId,
                                    razorpay_order_id: payment.razorpay_order_id,
                                    razorpay_payment_id: payment.razorpay_payment_id,
                                    razorpay_signature: payment.razorpay_signature
                                })
                            });

                            const verification = await verifyResponse.json();

                            if (!verifyResponse.ok || !verification.success) {
                                throw new Error(verification.error || "Payment verification failed.");
                            }

                            alert("Payment successful!");
                            window.location.reload();
                        } catch (error) {
                            alert(error.message);
                        }
                    },

                    modal: {
                        ondismiss: () => {
                            button.disabled = false;
                            button.textContent = "Pay Transportation Fee";
                        }
                    },

                    theme: { color: "#198754" }
                });

                checkout.on("payment.failed", (response) => {
                    alert(response.error?.description || "Payment failed.");
                    button.disabled = false;
                    button.textContent = "Pay Transportation Fee";
                });

                checkout.open();
            } catch (error) {
                alert(error.message);
                button.disabled = false;
                button.textContent = "Pay Transportation Fee";
            }
        });
    });

    // --------------------------------------------------
    // 4. VOLUNTEER: LIVE GPS TRACKING
    // --------------------------------------------------
    const activeWatches = new Map();

    document.querySelectorAll("[data-live-tracking]").forEach((button) => {
        button.addEventListener("click", () => {
            const donationId = button.dataset.liveTracking;

            if (!navigator.geolocation) {
                alert("GPS is not supported by this browser.");
                return;
            }

            if (activeWatches.has(donationId)) return;

            const status = document.getElementById(`gps-status-${donationId}`);
            button.disabled = true;
            if (status) status.textContent = "Starting live GPS...";

            const watchId = navigator.geolocation.watchPosition(
                async (position) => {
                    const location = {
                        lat: position.coords.latitude,
                        lng: position.coords.longitude
                    };

                    try {
                        const response = await fetch(`/volunteer/location/${donationId}`, {
                            method: "POST",
                            headers: { "Content-Type": "application/json" },
                            body: JSON.stringify(location)
                        });

                        const data = await response.json();

                        if (!response.ok) {
                            throw new Error(data.error || "Could not update location.");
                        }

                        if (status) {
                            status.textContent =
                                `Live location shared: ${location.lat.toFixed(5)}, ${location.lng.toFixed(5)}`;
                        }
                    } catch (error) {
                        if (status) status.textContent = error.message;
                    }
                },
                (error) => {
                    if (status) status.textContent = `GPS error: ${error.message}`;
                    stopTracking(donationId);
                },
                {
                    enableHighAccuracy: true,
                    maximumAge: 5000,
                    timeout: 15000
                }
            );

            activeWatches.set(donationId, watchId);
            button.textContent = "GPS Sharing Active";
        });
    });

    function stopTracking(donationId) {
        const watchId = activeWatches.get(donationId);

        if (watchId !== undefined) {
            navigator.geolocation.clearWatch(watchId);
            activeWatches.delete(donationId);
        }
    }

    // Stop GPS when the volunteer leaves the page.
    window.addEventListener("beforeunload", () => {
        activeWatches.forEach((watchId) => {
            navigator.geolocation.clearWatch(watchId);
        });
    });

    // --------------------------------------------------
    // 5. TRACKING PAGE: SHOW VOLUNTEER LIVE LOCATION
    // --------------------------------------------------
    const trackingElement = document.getElementById("tracking-data");

    if (trackingElement) {
        const donationId = trackingElement.dataset.donationId;
        const statusElement = document.getElementById("delivery-status");
        const updatedElement = document.getElementById("location-updated");
        const mapElement = document.getElementById("tracking-map");

        let map = null;
        let marker = null;

        if (mapElement && typeof L !== "undefined") {
            map = L.map(mapElement).setView([20.5937, 78.9629], 5);

            L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
                attribution: "&copy; OpenStreetMap contributors"
            }).addTo(map);
        }

        async function updateTracking() {
            try {
                const response = await fetch(`/api/tracking/${donationId}`);

                if (!response.ok) {
                    throw new Error("Unable to load tracking information.");
                }

                const data = await response.json();

                if (statusElement) {
                    statusElement.textContent = data.status || "Status unavailable";
                }

                if (updatedElement) {
                    updatedElement.textContent = data.updated_at
                        ? `Last location update: ${data.updated_at}`
                        : "Waiting for volunteer location...";
                }

                if (
                    map &&
                    data.volunteer_lat != null &&
                    data.volunteer_lng != null
                ) {
                    const position = [
                        Number(data.volunteer_lat),
                        Number(data.volunteer_lng)
                    ];

                    if (!marker) {
                        marker = L.marker(position).addTo(map)
                            .bindPopup("Volunteer live location");
                    } else {
                        marker.setLatLng(position);
                    }

                    map.setView(position, 15);
                }
            } catch (error) {
                if (statusElement) statusElement.textContent = error.message;
            }
        }

        updateTracking();
        const trackingTimer = window.setInterval(updateTracking, 5000);

        window.addEventListener("beforeunload", () => {
            window.clearInterval(trackingTimer);
        });
    }
});
