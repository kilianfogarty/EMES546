calculate_damage <- function(
    buildings,
    flood_depths,
    hazus_bld_long) {
  
  bld <- buildings %>%
    st_drop_geometry() %>%
    select(
      X,
      BLDG_ID,
      BUILD_TYPE,
      BLDG_VALUE
    )
  
  # Long-format depths:
  # one row per building per flood event
  depth_long <- flood_depths %>%
    pivot_longer(
      cols = starts_with("Design_"),
      names_to = "Scenario",
      values_to = "FloodDepth_ft"
    ) %>%
    mutate(
      FloodDepth_ft = round(FloodDepth_ft)
    ) %>%
    left_join(
      bld,
      by = "X"
    )
  
  # Only unique building-type/depth combinations need
  # interpolation, as in the Python implementation.
  unique_depths <- depth_long %>%
    distinct(BUILD_TYPE, FloodDepth_ft)
  
  # ----------------------------------------------------------
  # Interpolate building DDF
  # ----------------------------------------------------------
  
  unique_depths <- unique_depths %>%
    group_by(BUILD_TYPE) %>%
    group_modify(~ {
      
      bld_type <- .y$BUILD_TYPE[[1]]
      
      bld_curve <- hazus_bld_long %>%
        filter(SpecificOccupId == bld_type)
      
      if (nrow(bld_curve) == 0) {
        message(
          "DDFs for building type not found: ",
          bld_type
        )
        
        return(
          .x %>%
            mutate(
              PctDamage_Bld = NA_real_
            )
        )
      }
      
      x <- bld_curve$depth_ft
      
      y_bld <- bld_curve$pct_damage_bld
      
      .x %>%
        mutate(
          PctDamage_Bld = interp_ddf(
            FloodDepth_ft,
            x,
            y_bld
          ) / 100
        )
      
    }) %>%
    ungroup()
  
  # ----------------------------------------------------------
  # Join interpolated damage percentages back to buildings
  # ----------------------------------------------------------
  
  damage <- depth_long %>%
    left_join(
      unique_depths,
      by = c("BUILD_TYPE", "FloodDepth_ft")
    ) %>%
    mutate(
      # Python sets building values <= 0 to NA.
      BLDG_VALUE = ifelse(
        BLDG_VALUE <= 0,
        NA_real_,
        BLDG_VALUE
      ),
      
      USDDamage_Bld = BLDG_VALUE * PctDamage_Bld
      
    )
  
  damage
}
