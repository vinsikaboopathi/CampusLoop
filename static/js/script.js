
document.addEventListener("DOMContentLoaded", function () {

    // Confirm before removing an item
    document.querySelectorAll(".remove-link").forEach(function (link) {
        link.addEventListener("click", function (event) {
            if (!confirm("Are you sure you want to remove this item?")) {
                event.preventDefault();
            }
        });
    });

    // Image fallback
    document.querySelectorAll(".product-image img, .detail-image img").forEach(function (image) {
        image.addEventListener("error", function () {
            this.style.display = "none";
            this.parentElement.textContent = "📦";
        });
    });

    // Product form price hints
    const listingType = document.getElementById("listingType");

    if (listingType) {
        listingType.addEventListener("change", function () {
            console.log("Selected listing type:", this.value);
        });
    }

});
